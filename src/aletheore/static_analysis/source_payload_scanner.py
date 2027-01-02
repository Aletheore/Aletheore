"""Payloads inside ordinary source files that run on import, require or execution rather than at install time.

Install hooks are covered by build_hook_scanner. Malicious packages and repositories also put the payload in the module
that gets imported, so this looks in code files for the few shapes that have essentially no legitimate use in application
code: running a decoded or downloaded value, a reverse shell, or sending to an out-of-band callback or request-catcher
host. It deliberately does not flag "reads the hostname and makes a network call", which is ordinary telemetry code.
Test, fixture and documentation folders are skipped because security projects keep payload samples there.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from aletheore.safe_io import record_unreadable
from aletheore.static_analysis.build_hook_scanner import _SIGNATURES, _script_behavior_markers, piped_downloads
from aletheore.static_analysis.source_integrity_scanner import _CODE_EXTENSIONS, _SKIP_DIRS

_MAX_FILES = 200_000
_MAX_BYTES = 2 * 1024 * 1024
# Data and documentation folders: security projects keep payload samples there, and nothing in them runs.
_SKIP_PATH_PARTS = {"fixtures", "fixture", "testdata", "docs", "doc", "examples", "example", "samples"}
# Test code is scanned: it runs on every `pytest`, `npm test`, `mvn install` or CI job, so skipping it would let a
# payload hide in `src/test/java` or `spec/spec_helper.rb`. Findings there stay low-confidence hints, because
# security tooling also keeps samples in its tests.
_TEST_PATH_PARTS = {"tests", "test", "__tests__", "spec", "specs"}
_OOB_HOST = re.compile(
    r"(?i)\b(?:[\w-]+\.)?(?:oastify\.com|burpcollaborator\.net|interact\.sh|oast\.(?:pro|live|site|online|fun|me)|dnslog\.cn|canarytokens\.com|"
    r"webhook\.site|typedwebhook\.tools|requestbin\.(?:com|net)|pipedream\.net|grabify\.link|iplogger\.(?:org|com|ru))\b"
)
_SOURCE_SIGNATURES = ("download-and-run", "decode-and-run", "reverse-shell")
_MESSAGES = {
    "download-and-run": "downloads code and runs it",
    "decode-and-run": "decodes or decrypts a value and executes it",
    "reverse-shell": "opens a reverse shell",
    "oob-callback": "sends data to an out-of-band callback or request-catcher host",
}


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, max(index, 0)) + 1


_ANCHOR_WORDS = (
    "curl", "wget", "iex", "mshta", "regsvr32", "certutil", "powershell", "pwsh", "urlopen", "/dev/tcp", "mkfifo", "nc -", "ncat ", "pty.spawn", "fernet", ".decrypt(",
    "oastify", "burpcollab", "interact.sh", "oast.", "dnslog", "canarytoken", "webhook.site", "typedwebhook", "requestbin", "pipedream", "grabify", "iplogger",
)
_BARE_CALL = re.compile(r"(?<![.\w])(?:eval|exec)[ \t]*\(")  # `.exec(` and `foo_exec(` are ordinary names
_PER_WORD_CAP = 100
_EXEC_CONTEXT = re.compile(r"exec|system|spawn|popen|subprocess|child_process|shell|\bsh\s+-c|bash\s+-c|\brun\s*\(|\bcall\s*\(|Runtime|`", re.IGNORECASE)
_PIPE_DOWNLOADER = re.compile(r"(?i)\b(?:curl|wget)\b")
_PIPE_SHELL = re.compile(_PIPE_DOWNLOADER.pattern + r"[^\n|;]*\|\s*(?:sudo\s+)?(?:ba|z|da|k|c)?sh\b")
_NET_REVERSE = re.compile(r"net\.Socket|require\(\s*['\"]net['\"]\s*\)")
_WINDOW_BEFORE = 240
_WINDOW_AFTER = 560
_MAX_ANCHORS = 600
_MAX_WINDOW = 2400  # a merged window never grows past this, so dense anchors cannot turn into a scan of the whole file


def _anchors(text: str) -> tuple[list[int], bool]:
    """Positions of anchor words, found with plain substring search (a case-insensitive regex alternation here dominated the scan time)."""
    low = text.lower()
    if len(low) != len(text):  # a few letters grow when lower-cased, which would shift every later position
        low = "".join(char.lower() if len(char.lower()) == 1 else char for char in text)
    positions: list[int] = []
    capped = False
    for word in _ANCHOR_WORDS:
        index = low.find(word)
        taken = 0
        while index >= 0:
            if taken >= _PER_WORD_CAP:
                capped = True
                break
            positions.append(index)
            taken += 1
            index = low.find(word, index + len(word))
    for taken, call in enumerate(_BARE_CALL.finditer(low)):
        if taken >= _PER_WORD_CAP * 4:
            capped = True
            break
        positions.append(call.start())
    if "net" in low and ("require('net')" in low or 'require("net")' in low or "net.socket" in low):
        positions.append(low.find("net"))
    positions.sort()
    if len(positions) > _MAX_ANCHORS:
        capped = True
    return positions[:_MAX_ANCHORS], capped


def _windows(text: str) -> tuple[list[tuple[int, str]], bool]:
    """Slices of the file around each anchor, merged up to a size limit, so the heavy signature patterns never scan the whole file."""
    spans: list[list[int]] = []
    positions, capped = _anchors(text)
    for position in positions:
        start, end = max(0, position - _WINDOW_BEFORE), min(len(text), position + _WINDOW_AFTER)
        if spans and start <= spans[-1][1] and end - spans[-1][0] <= _MAX_WINDOW:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return [(start, text[start:end]) for start, end in spans], capped


def _current_command(prefix: str) -> str | None:
    """The simple command a shell line is in the middle of, or None when the line has turned into a comment."""
    start, quote, index = 0, "", 0
    escaped_index = -2
    last_case, case_checked = -1, 0
    outer: list[tuple[int, str, str]] = []  # the command around each open substitution
    while index < len(prefix):
        char = prefix[index]
        if char == "\\" and quote != "'":
            escaped_index = index + 1
            index += 2
            continue
        if quote != "'" and prefix.startswith("$(", index):
            outer.append((start, quote, ")"))
            start, quote, index = index + 2, "", index + 2
            continue
        if char == "`" and quote != "'":
            if outer and outer[-1][2] == "`":
                start, quote, _ = outer.pop()
            else:
                outer.append((start, quote, "`"))
                start, quote = index + 1, ""
        elif quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == ")" and outer and outer[-1][2] == ")" and prefix[index - 1] != "(":
            # A `case` pattern or `f()` has a parenthesis that closes nothing.
            # Reuse the earlier search, allowing for a partial "case " at its end.
            last_case = max(last_case, prefix.rfind("case ", case_checked, index))
            case_checked = max(0, index - 4)
            if last_case < start:
                start, quote, _ = outer.pop()
        elif char in ";&|":
            start = index + 1
        elif char == "#" and (index == 0 or (index - 1 != escaped_index and prefix[index - 1] in " \t;&|(")):
            return None
        index += 1
    return prefix[start:].lstrip()


def _accepts_pipeline(text: str, start: int, shell: bool) -> bool:
    if shell:
        line_start = text.rfind("\n", 0, start) + 1
        command = _current_command(text[line_start:start])
        return command is not None and not command.startswith(("echo ", "printf "))
    return _EXEC_CONTEXT.search(text[max(0, start - 160):start]) is not None


def _whole_source_pipeline(text: str, shell: bool) -> tuple[int | None, bool]:
    # Charge repeated shell line prefixes against a file-sized budget.
    remaining = len(text)
    for match in piped_downloads(text, _PIPE_DOWNLOADER):
        start = match.start()
        if shell:
            remaining -= start - (text.rfind("\n", 0, start) + 1)
            if remaining < 0:
                return None, True
        if _accepts_pipeline(text, start, shell):
            return start, False
    return None, False


def analyze_source(path: str, text: str, *, in_test_code: bool = False, truncated: bool = False) -> list[dict]:
    matched: dict[str, int] = {}
    windows, capped = _windows(text)
    shell = path.lower().endswith((".sh", ".bash", ".zsh"))
    for offset, window in windows:
        for name in _SOURCE_SIGNATURES:
            if name in matched:
                continue
            for match in _SIGNATURES[name].finditer(window):
                if (name == "download-and-run" and _PIPE_SHELL.fullmatch(match.group().strip())
                        and not _accepts_pipeline(window, match.start(), shell)):
                    continue
                matched[name] = offset + match.start()
                break
        if "oob-callback" not in matched:
            oob = _OOB_HOST.search(window)
            if oob:
                matched["oob-callback"] = offset + oob.start()
    pipeline_capped = False
    if "download-and-run" not in matched:
        # Preserve window findings and use the whole text to recover pipelines the windows missed.
        position, pipeline_capped = _whole_source_pipeline(text, shell)
        if position is not None:
            matched["download-and-run"] = position
    if "reverse-shell" not in matched and _NET_REVERSE.search(text):
        markers = _script_behavior_markers(text)
        if "js-reverse-shell" in markers:
            matched["reverse-shell"] = _NET_REVERSE.search(text).start()
    findings = []
    if capped:
        findings.append({
            "tool": "source_payloads", "rule_id": "source-payload-limit", "severity": "minor", "type": "security", "category": "supply-chain",
            "confidence": "LOW", "cwe": "CWE-1050", "path": path, "line": 1, "hint": True, "payload_signatures": [],
            "message": "This file mentions suspicious keywords more often than the scanner examines; a payload could be hidden among them, so review it by hand.",
            "fix": "Split or simplify the file, or review it manually.",
        })
    if pipeline_capped:
        findings.append({
            "tool": "source_payloads", "rule_id": "source-payload-limit", "severity": "minor", "type": "security", "category": "supply-chain",
            "confidence": "LOW", "cwe": "CWE-1050", "path": path, "line": 1, "hint": True, "payload_signatures": [],
            "message": "This script has download-to-shell pipelines so far along very long lines that the scanner stopped examining them; one of them could run a download, so review it by hand.",
            "fix": "Split the long lines, or review the file manually.",
        })
    if truncated:
        findings.append({
            "tool": "source_payloads", "rule_id": "source-payload-limit", "severity": "minor", "type": "security", "category": "supply-chain",
            "confidence": "LOW", "cwe": "CWE-1050", "path": path, "line": 1, "hint": True, "payload_signatures": [],
            "message": f"Only the first {_MAX_BYTES // (1024 * 1024)} MB of this source file were examined; a payload placed after that would not be seen, so review the rest by hand.",
            "fix": "Review the end of the file manually, or split it.",
        })
    for name, position in matched.items():
        confidence = "HIGH" if len(matched) >= 2 else "MEDIUM"
        finding = {
            "tool": "source_payloads", "rule_id": f"source-payload-{name}", "severity": "critical" if confidence == "HIGH" else "major",
            "type": "security", "category": "supply-chain", "confidence": confidence, "cwe": "CWE-506", "path": path, "line": _line_of(text, position),
            "message": f"This source file {_MESSAGES[name]}; code that does this on import or require is a common malware shape.",
            "hint": False, "payload_signatures": sorted(matched),
            "fix": "Review what the code fetches, decodes or sends; remove it or document and pin the behaviour.",
        }
        if in_test_code:
            finding.update({
                "severity": "minor", "confidence": "LOW", "hint": True, "in_test_code": True,
                "message": f"This test file {_MESSAGES[name]}. Test code runs in CI and on developer machines, so check it is an inert sample and not a payload.",
            })
        findings.append(finding)
    return findings


def check_source_payloads(repo_path: Path) -> dict:
    root = Path(repo_path).resolve()
    root_text = str(root)
    findings: list[dict] = []
    files_seen = 0
    truncated = False
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and d.lower() not in _SKIP_PATH_PARTS)
        prefix = "" if current == root_text else current[len(root_text) + 1:].replace(os.sep, "/") + "/"
        for name in sorted(names):
            if os.path.splitext(name.lower())[1] not in _CODE_EXTENSIONS:
                continue
            path = Path(current) / name
            if path.is_symlink():
                continue
            files_seen += 1
            if files_seen > _MAX_FILES:
                truncated = True
                break
            try:
                with path.open("rb") as handle:
                    raw = handle.read(_MAX_BYTES + 1)
            except OSError:
                record_unreadable(path, "source payload scan could not read the file")
                continue
            rel = prefix + name
            in_test_code = any(part.lower() in _TEST_PATH_PARTS for part in rel.split("/")[:-1])
            findings.extend(analyze_source(
                rel, raw[:_MAX_BYTES].decode("utf-8", errors="replace"),
                in_test_code=in_test_code, truncated=len(raw) > _MAX_BYTES,
            ))
        else:
            continue
        break
    result = {"checked": True, "reason": None, "findings": findings, "files_scanned": files_seen}
    if truncated:
        result["tools_skipped"] = [f"source_payloads: stopped after {_MAX_FILES} candidate files"]
    return result
