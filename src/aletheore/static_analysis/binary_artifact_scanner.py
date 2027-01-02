"""Flag executable artifacts committed to a repository where no source can be reviewed.

A pull request can add a compiled library, a jar, a Python bytecode file, a WebAssembly module, a .NET assembly, a
phar or an archive full of them. Source scanners see nothing there. This scanner identifies each such file from its
magic bytes (a renamed file is still found), parses it in a resource-limited subprocess (a hostile file cannot
crash or hang the scan), and reports what it can do and what it carries:

  * capabilities taken from the imports or API references (process execution, network, dynamic code loading,
    process injection, persistence, credential access, anti-analysis, input capture);
  * payload signatures and embedded secrets in its strings (the same signatures the build-hook scanner uses);
  * packing, writable-and-executable memory, malformed structure, unsafe archive members, disguised file types.

Everything is deterministic and nothing is executed. Zword (a decompiler) is used as an optional deepening step for
binaries whose imports are already suspicious (see zword_bridge.py); the decision to report never depends on it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aletheore.safe_io import record_unreadable
from aletheore.scanner.graph import _parallel_parse_disabled
from aletheore.static_analysis.binary_probe import sniff
from aletheore.static_analysis.build_hook_scanner import payload_signatures  # noqa: F401  (re-exported for tests)

_SKIP_DIRS = {".git"}
_MAX_ARTIFACTS = 400
_MAX_FILE_BYTES = 512 * 1024 * 1024
_PROBE_TIMEOUT_SECONDS = 60
# The whole stage's budget. Without it a hostile repository with 400 binaries that each hang the parser could
# hold a scan for 400 x 60 s / 4 workers, about 100 minutes; artifacts left when it runs out are reported.
_TOTAL_BUDGET_SECONDS = 600
_WORKERS = 4
# A probe holds its whole artifact in memory, so a memory-constrained worker (ALETHEORE_DISABLE_PARALLEL_PARSE)
# runs one at a time and takes smaller files.
_CONSTRAINED_MAX_FILE_BYTES = 128 * 1024 * 1024
_HEAD_BYTES = 1_048_576 + 64
_STRONG = {"download-and-run", "decode-and-run", "reverse-shell", "persistence"}

_EXECUTABLE_KINDS = {"elf", "pe", "macho", "dotnet-assembly", "jvm-class", "python-bytecode", "wasm-module",
                     "android-dex", "php-phar", "static-library"}
_CONTAINER_KINDS = {"zip-archive", "tar-archive", "7z-archive", "rar-archive"}
_DISGUISE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".svg", ".txt", ".md", ".json", ".csv", ".xml", ".yml",
    ".yaml", ".pdf", ".ttf", ".otf", ".woff", ".woff2", ".mp3", ".mp4", ".wav", ".mov", ".log", ".html", ".css", ".map",
}
_ARCHIVE_EXTENSIONS = {".zip", ".jar", ".war", ".ear", ".apk", ".aar", ".whl", ".egg", ".nupkg", ".vsix", ".xpi", ".crx",
                       ".tar", ".tgz", ".gz", ".bz2", ".xz", ".gem", ".phar", ".a", ".7z", ".rar", ".docx", ".xlsx", ".pptx", ".odt"}

_REDUCED_NOTE = (" Its imports were not read because the optional binary-analysis packages are not installed, "
                 "so what it can do is not known (pip install 'aletheore[binary]').")
_RISK_PARTNERS = {"dynamic-code", "persistence", "credential-access", "anti-analysis", "injection"}


def _source_root() -> str:
    return str(Path(__file__).resolve().parents[2])


def _stop_tree(process: subprocess.Popen) -> None:
    """Kill the probe and everything it started (an archive extractor would otherwise outlive it)."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)  # the probe leads its own group
        except (ProcessLookupError, PermissionError):
            pass
    elif process.poll() is None:
        taskkill = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=30, check=False)  # nosec B603
        except (OSError, subprocess.TimeoutExpired):
            pass
    process.kill()


def _run_probe(path: Path, display: str) -> tuple[list[dict] | None, str | None]:
    # The parent owns the probe's scratch space: a killed probe cannot remove its own copies of the artifact.
    scratch = tempfile.mkdtemp(prefix="aletheore-scan-")
    try:
        return _run_probe_in(path, display, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _run_probe_in(path: Path, display: str, scratch: str) -> tuple[list[dict] | None, str | None]:
    code = "import sys; sys.path[:0]=[sys.argv.pop(1)]; from aletheore.static_analysis.binary_probe import main; main()"
    environment = {"PATH": os.environ.get("PATH", ""), "ALETHEORE_SRC": _source_root(), "PYTHONDONTWRITEBYTECODE": "1",
                   "HOME": scratch, "TMPDIR": scratch, "TEMP": scratch, "TMP": scratch}
    # Windows needs SYSTEMROOT for a child interpreter to start at all.
    if "SYSTEMROOT" in os.environ:
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    try:
        process = subprocess.Popen(  # nosec B603 - fixed argv, no shell, the interpreter is our own
            [sys.executable, "-I", "-c", code, _source_root(), str(path), display],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment, start_new_session=True,
        )
    except OSError as error:
        return None, f"could not start the analyzer ({type(error).__name__})"
    try:
        stdout, stderr = process.communicate(timeout=_PROBE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return None, f"analysis exceeded {_PROBE_TIMEOUT_SECONDS}s"
    finally:
        _stop_tree(process)
        process.communicate()
    if process.returncode != 0:
        reason = "the analyzer crashed" if process.returncode < 0 else f"the analyzer exited {process.returncode}"
        lines = stderr.decode("utf-8", "replace").strip().splitlines()
        if lines:
            reason += f": {lines[-1][:200]}"
        return None, reason
    try:
        return json.loads(stdout.decode("utf-8", "replace"))["facts"], None
    except (ValueError, KeyError):
        return None, "the analyzer returned unreadable output"


def _union(facts: list[dict], key: str) -> dict[str, list[str]]:
    merged: dict[str, list[str]] = {}
    for fact in facts:
        for cap, names in (fact.get(key) or {}).items():
            merged.setdefault(cap, [])
            for name in names:
                if name not in merged[cap]:
                    merged[cap].append(name)
    return merged


def _risk(caps: dict, packed: bool) -> bool:
    kinds = set(caps)
    if {"injection", "input-capture"} & kinds and (kinds - {"deserialization"}) - {"injection", "input-capture"}:
        return True
    if "injection" in kinds:
        return True
    if "process-exec" in kinds and "network" in kinds and (kinds & _RISK_PARTNERS or packed):
        return True
    return "credential-access" in kinds and "network" in kinds and "process-exec" in kinds


def _finding(path: str, rule: str, message: str, confidence: str, *, cwe: str = "CWE-506", signatures: list[str] | None = None,
             extra: dict | None = None) -> dict:
    severity = {"HIGH": "critical", "MEDIUM": "major"}.get(confidence, "minor")
    finding = {
        "tool": "binary_artifacts", "rule_id": f"committed-binary-{rule}", "severity": severity, "type": "security",
        "category": "supply-chain", "confidence": confidence, "cwe": cwe, "path": path, "line": 1, "message": message,
        "hint": confidence == "LOW", "payload_signatures": signatures or [],
        "fix": "Replace the committed binary with reviewable source and a reproducible build, or document and verify its origin.",
    }
    if extra:
        finding.update(extra)
    return finding


def _findings_for(path: str, extension: str, facts: list[dict], source_missing: bool) -> list[dict]:
    findings: list[dict] = []
    kinds = sorted({fact.get("kind", "") for fact in facts})
    top = facts[0] if facts else {}
    executable = [fact for fact in facts if fact.get("kind") in _EXECUTABLE_KINDS or fact.get("kind") == "text-member"]
    caps = _union(facts, "capabilities")
    flags_all = [fact.get("flags") or {} for fact in facts]
    packed = any(flag.get("packed") == "upx" or (flag.get("packed") and flag.get("rwx")) for flag in flags_all)
    signatures = sorted({s for fact in facts for s in (fact.get("text") or {}).get("signatures", [])})
    secrets = [(fact.get("member") or "", s) for fact in facts for s in (fact.get("text") or {}).get("secrets", [])]
    reduced = any(flag.get("reduced") for flag in flags_all)
    incomplete = reduced or any(flag.get("unparsed") for flag in flags_all)
    if caps:
        summary = ", ".join(sorted(caps)) + (" (incomplete)" if incomplete else "")
    else:
        summary = "unknown" if incomplete else "no notable imports"

    primary_kind = top.get("kind", "binary")
    if executable or top.get("kind") in _CONTAINER_KINDS and any(f.get("kind") in _EXECUTABLE_KINDS for f in facts):
        label = primary_kind if primary_kind not in _CONTAINER_KINDS else f"{primary_kind} holding {', '.join(k for k in kinds if k in _EXECUTABLE_KINDS)}"
        findings.append(_finding(path, "artifact", f"Executable artifact committed without source ({label}); it can do: {summary}.{_REDUCED_NOTE if reduced else ''}", "LOW", cwe="CWE-829",
                                 extra={"reduced_analysis": True} if reduced else None))
    wrapper = any(flag.get("wrapper_shape") for flag in flags_all) and not signatures
    if wrapper:
        if any(flag.get("wrapper_unreadable") for flag in flags_all):
            findings.append(_finding(path, "wrapper-jar-unverified", "This file holds a build-tool wrapper jar but could not be read again to verify its checksum; treat it as untrusted.", "MEDIUM", cwe="CWE-494"))
        elif any(flag.get("wrapper_official") for flag in flags_all):
            findings.append(_finding(path, "wrapper-jar", "Build-tool wrapper jar matches the vendor's published checksum.", "LOW", cwe="CWE-829"))
        else:
            findings.append(_finding(path, "wrapper-jar-unverified", "Build-tool wrapper jar does not match any published Gradle or Maven wrapper checksum; it runs on every build, so treat it as untrusted until replaced.", "MEDIUM", cwe="CWE-494"))
    elif _risk(caps, packed):
        strong = any(s in _STRONG for s in signatures)
        findings.append(_finding(path, "capabilities", f"Binary combines risky capabilities ({summary}){' and a payload signature' if strong else ''}.",
                                 "HIGH" if strong else "MEDIUM", signatures=signatures))
    elif signatures:
        strong = [s for s in signatures if s in _STRONG]
        if strong or len(signatures) >= 2:
            findings.append(_finding(path, "payload", f"Strings inside this binary match payload signatures: {', '.join(signatures)}.",
                                     "HIGH" if strong and len(signatures) >= 2 else "MEDIUM", signatures=signatures))
    for member, secret in secrets[:5]:
        where = f" in {member}" if member else ""
        findings.append(_finding(path, "secret", f"A credential ({secret['pattern']}) is embedded in this binary{where}: {secret['preview']}.", "HIGH", cwe="CWE-798"))
    for fact in facts:
        for hidden in (fact.get("hidden_payloads") or [])[:5]:
            findings.append(_finding(path, "obfuscated-payload", f"A payload hidden from `strings` ({hidden['how']}) decrypts to: {hidden['text'][:100]}", "HIGH",
                                     signatures=["decode-and-run"], extra={"recovered_by": "key search"}))
    opaque = max((flag.get("opaque_blobs") or 0 for flag in flags_all), default=0)
    if opaque and not any(f["rule_id"] == "committed-binary-obfuscated-payload" for f in findings):
        findings.append(_finding(path, "opaque-data", f"This executable can run commands and carries {opaque} opaque, ciphertext-like data blocks that no key or simple cipher in the binary decodes. "
                                 "If it decrypts them at run time with a key that is derived or fetched later, the payload cannot be recovered statically.", "LOW", cwe="CWE-656"))
    if packed:
        findings.append(_finding(path, "packed", "Binary is packed or has writable-and-executable memory, which hides its code from review.", "MEDIUM"))
    if any(flag.get("malformed") for flag in flags_all):
        findings.append(_finding(path, "malformed", "Binary structure is malformed in a way that defeats standard parsers.", "MEDIUM", cwe="CWE-1050"))
    unsafe = [flag for flag in flags_all if flag.get("unsafe_names") or flag.get("symlinks") or flag.get("device_members") or flag.get("bomb_members")
              or flag.get("extraction_limit") or flag.get("bomb_or_corrupt") or flag.get("too_many_entries") or flag.get("depth_limit") or flag.get("truncated") or flag.get("declared_size")]
    if unsafe:
        reasons = sorted({key for flag in unsafe for key in flag if key in {"unsafe_names", "symlinks", "device_members", "bomb_members", "bomb_or_corrupt",
                                                                            "too_many_entries", "depth_limit", "truncated", "declared_size",
                                                                            "extraction_limit"}})
        findings.append(_finding(path, "archive-unsafe", f"Archive is unsafe or evades inspection ({', '.join(reasons)}).", "MEDIUM", cwe="CWE-22"))
    if any(flag.get("encrypted") for flag in flags_all):
        weak = next((flag["weak_password"] for flag in flags_all if flag.get("weak_password")), None)
        if weak:
            findings.append(_finding(path, "archive-encrypted", f"Encrypted archive opened with the common password '{weak}'; its contents were inspected. Encrypted archives hide files from review.", "MEDIUM", cwe="CWE-312"))
        else:
            findings.append(_finding(path, "archive-encrypted", "Encrypted archive that no common password opens; its contents cannot be inspected, so treat it as hostile until the owner can account for it.", "MEDIUM", cwe="CWE-312"))
    elif any(flag.get("not_inspected") for flag in flags_all):
        findings.append(_finding(path, "archive-not-inspected", "This archive format cannot be opened, so its contents were not inspected.", "LOW", cwe="CWE-829"))
    left_out: list[str] = []
    for flag in flags_all:
        oversized = flag.get("oversized_member")
        left_out += ([oversized] if oversized else []) + list(flag.get("unreadable_members") or [])
    if left_out:
        findings.append(_finding(path, "partly-inspected", f"{len(left_out)} member(s) of this archive were not inspected because they are too large or unreadable, starting with {left_out[0][:120]}.",
                                 "LOW", cwe="CWE-829", extra={"partial_coverage": True}))
    for flag in flags_all:
        manifest = flag.get("manifest") or {}
        if manifest.get("Premain-Class") or manifest.get("Agent-Class") or manifest.get("Launcher-Agent-Class"):
            findings.append(_finding(path, "java-agent", "Jar declares a Java agent, which runs inside any JVM that loads it.", "MEDIUM"))
        if flag.get("serialized_metadata"):
            findings.append(_finding(path, "phar-metadata", "Phar metadata holds a serialized PHP object; PHP unserializes it when the phar is opened.", "MEDIUM", cwe="CWE-502"))
    if any(f.get("kind") == "python-bytecode" for f in facts) and source_missing:
        findings.append(_finding(path, "bytecode-without-source", "Compiled Python bytecode is committed without its source file.", "MEDIUM"))
    if extension in _DISGUISE_EXTENSIONS and (executable or any(f.get("kind") in _CONTAINER_KINDS for f in facts)):
        findings.append(_finding(path, "disguised", f"File has the extension {extension} but its content is {primary_kind}.", "MEDIUM", cwe="CWE-1007"))
    return findings


def _is_candidate(head: bytes, name: str) -> bool:
    if sniff(head, name):
        return True
    return name.lower().endswith(".phar")


def check_binary_artifacts(repo_path: Path) -> dict:
    root = Path(repo_path).resolve()
    root_text = str(root)
    candidates: list[tuple[Path, str]] = []
    findings: list[dict] = []
    skipped: list[str] = []
    unreadable: list[str] = []
    walked = 0
    constrained = _parallel_parse_disabled()
    max_file_bytes = _CONSTRAINED_MAX_FILE_BYTES if constrained else _MAX_FILE_BYTES

    def discovery_error(error: OSError, path: Path) -> None:
        # Aletheore's own SQLite journals come and go mid-walk; a vanished repository file is still reported.
        if isinstance(error, FileNotFoundError) and ".aletheore" in path.relative_to(root).parts:
            return
        record_unreadable(path, f"binary discovery could not read path: {error.strerror or type(error).__name__}")
        unreadable.append(path.relative_to(root).as_posix())

    for current, dirs, names in os.walk(root, followlinks=False, onerror=lambda error: discovery_error(error, Path(error.filename or root))):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        prefix = "" if current == root_text else current[len(root_text) + 1:].replace(os.sep, "/") + "/"
        for name in sorted(names):
            walked += 1
            path = Path(current) / name
            try:
                info = path.lstat()
                size = info.st_size
                if not stat.S_ISREG(info.st_mode) or size < 4:
                    continue
                with path.open("rb") as handle:
                    head = handle.read(_HEAD_BYTES)
            except OSError as error:
                discovery_error(error, path)
                continue
            relative = prefix + name
            if not _is_candidate(head, name):
                continue
            if size > max_file_bytes:
                findings.append(_finding(relative, "unanalyzable", f"Binary is {size // (1024 * 1024)} MB, over the {max_file_bytes // (1024 * 1024)} MB analysis limit, so it was not inspected.", "MEDIUM", cwe="CWE-1050"))
                continue
            if len(candidates) >= _MAX_ARTIFACTS:
                skipped.append(relative)
                continue
            candidates.append((path, relative))
    if skipped:
        findings.append(_finding(f"{len(skipped)} binary artifacts", "limit", f"{len(skipped)} more binary artifacts were not analyzed (limit {_MAX_ARTIFACTS}), starting with {skipped[0]}.", "MEDIUM", cwe="CWE-1050"))

    deadline = time.monotonic() + _TOTAL_BUDGET_SECONDS
    out_of_time: list[str] = []

    def analyze(item: tuple[Path, str]) -> list[dict]:
        path, relative = item
        if time.monotonic() > deadline:
            out_of_time.append(relative)
            return []
        facts, error = _run_probe(path, relative)
        if facts is None:
            record_unreadable(path, f"binary analysis failed: {error}")
            return [_finding(relative, "unanalyzable", f"Binary could not be analyzed within resource bounds ({error}); treat it as hostile.", "MEDIUM", cwe="CWE-1050")]
        if any((fact.get("flags") or {}).get("wrapper_shape") for fact in facts):
            import hashlib

            from aletheore.static_analysis.wrapper_hashes import GRADLE_WRAPPER_SHA256, MAVEN_WRAPPER_SHA1

            try:
                raw = path.read_bytes()
            except OSError:
                record_unreadable(path, "binary scan could not read the file again to verify its wrapper checksum")
                facts[0].setdefault("flags", {})["wrapper_unreadable"] = True
            else:
                official = hashlib.sha256(raw).hexdigest() in GRADLE_WRAPPER_SHA256 or hashlib.sha1(raw).hexdigest() in MAVEN_WRAPPER_SHA1  # nosec B324 - published checksum lookup
                facts[0].setdefault("flags", {})["wrapper_official"] = official
        sibling_missing = False
        if any(f.get("kind") == "python-bytecode" for f in facts):
            sibling_missing = not _python_source_exists(path)
        result = _findings_for(relative, path.suffix.lower(), facts, sibling_missing)
        if result:
            from aletheore.static_analysis.zword_bridge import deepen

            result = deepen(path, relative, facts, result)
        return result

    with ThreadPoolExecutor(max_workers=1 if constrained else _WORKERS) as pool:
        for result in pool.map(analyze, candidates):
            findings.extend(result)
    if out_of_time:
        out_of_time.sort()
        findings.append(_finding(
            f"{len(out_of_time)} binary artifacts", "limit",
            f"{len(out_of_time)} binary artifacts were not analyzed because the {_TOTAL_BUDGET_SECONDS}s stage budget ran out, starting with {out_of_time[0]}.",
            "MEDIUM", cwe="CWE-1050",
        ))
    output = {"checked": True, "reason": None, "findings": findings, "artifacts_analyzed": len(candidates) - len(out_of_time)}
    reasons = []
    if skipped:
        reasons.append(f"binary_artifacts: stopped after {_MAX_ARTIFACTS} artifacts")
    if out_of_time:
        reasons.append(f"binary_artifacts: {len(out_of_time)} artifacts left when the {_TOTAL_BUDGET_SECONDS}s budget ran out")
    if unreadable:
        reasons.append(f"binary_artifacts: {len(unreadable)} path(s) could not be read during discovery, starting with {unreadable[0]}")
    reduced = sum(1 for finding in findings if finding.get("reduced_analysis"))
    if reduced:
        reasons.append(f"binary_artifacts: the imports of {reduced} artifact(s) were not read; install the optional packages with pip install 'aletheore[binary]'")
    partial = sum(1 for finding in findings if finding.get("partial_coverage"))
    if partial:
        reasons.append(f"binary_artifacts: {partial} archive(s) had members that were not inspected")
    if reasons:
        output["tools_skipped"] = reasons
    return output


# The last tag only, since a module name can hold something like ".pypy3". An unknown
# implementation's tag is the last dotted part.
_CACHE_TAG = re.compile(r"(?:\.(?:cpython|pypy)-?\d+\w*(?:-pytest-[\w.]+)?|\.[^.]+)(?:\.opt-\w+)?$")


def _python_source_exists(pyc: Path) -> bool:
    """Source for foo.pyc is foo.py beside it, or, for __pycache__/foo.cpython-312.pyc, foo.py one level up."""
    if pyc.suffix.lower() != ".pyc":
        return False
    if pyc.parent.name == "__pycache__":
        # The tag can hold dots (cpython-311.opt-1, cpython-311-pytest-9.2.0).
        stem = _CACHE_TAG.sub("", pyc.stem)
        return (pyc.parent.parent / (stem + ".py")).is_file()
    return pyc.with_name(pyc.stem + ".py").is_file()
