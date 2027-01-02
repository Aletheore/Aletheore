"""Run installed language checkers without loading project build configuration.

Only compiler/type-checker front ends are invoked. Commands use explicit
source paths, generated empty configuration where supported, no build-system
targets, no test execution, and no network-dependent package resolution. This
keeps the useful L1-L3 diagnostics available without running repository hooks.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess  # nosec B404 - only invokes explicitly located language checkers with shell=False
import tempfile
import unicodedata
from bisect import bisect_left
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from aletheore import tree_walk
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis._exclusions import excluded_dir_names
from aletheore.subprocess_utils import command_argv

_MAX_FILES = 500
_MAX_OUTPUT_CHARS = 2_000_000
_TIMEOUT_SECONDS = 60
_SOURCE_LANGUAGES = (
    "python", "javascript", "typescript", "go", "rust", "java", "kotlin",
    "ruby", "php", "c", "cpp", "csharp", "swift",
)
_EXTENSIONS_BY_LANGUAGE: dict[str, set[str]] = {}
for _extension, (_language, _grammar) in LANGUAGE_BY_EXTENSION.items():
    if _language in _SOURCE_LANGUAGES:
        _EXTENSIONS_BY_LANGUAGE.setdefault(_language, set()).add(_extension)


# Compile-time include constructs. A compiler diagnostic quotes the text it could not parse, so a source
# file that includes a file outside the repository (an absolute path, "..", a symlink out, or a path built
# by a macro) can make the checker copy that file into a finding. Such files are never handed to a
# compiler; each one is reported instead, because the construct is a hostile indicator in itself.
_RUST_INCLUDE = re.compile(r"\b(?:include_str|include_bytes|include)\s*!|#\s*!?\s*\[\s*(?:r#)?path\b")
_RUST_LITERAL_INCLUDE = re.compile(r'\b(?:include_str|include_bytes|include)\s*!\s*[(\[{]\s*"([^"\\\n]*)"\s*[)\]}]')
_RUST_LITERAL_PATH = re.compile(r'#\s*!?\s*\[\s*(?:r#)?path\s*=\s*"([^"\\\n]*)"\s*\]')
_C_INCLUDE = re.compile(r"^[ \t]*(?:%:|#)[ \t]*(include_next|include|import|embed)\b(.*)$", re.MULTILINE)
_C_INCLUDE_TARGET = re.compile(r'^\s*(?:"([^"\n]*)"|<([^>\n]*)>)')
_OUTSIDE_FINDING_ID = "source-reads-outside-repository"
_MAX_INCLUDE_CLOSURE = 1_000
_MAX_RUST_MODULE_FILES = 20_000
# Strings and character literals are matched first so that a "/*" inside one is not taken for a comment.
_C_LIKE_TOKEN = re.compile(
    r'r(#*)"[\s\S]*?"\1|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])\'|(/\*[\s\S]*?\*/|//[^\n]*)'
)


def _without_comments(text: str) -> str:
    def blank(match: re.Match[str]) -> str:
        comment = match.group(2)
        return match.group(0) if comment is None else " " + "\n" * comment.count("\n")

    return _C_LIKE_TOKEN.sub(blank, text.replace("\\\n", ""))


def _path_stays_inside(reference: str, source: Path, repo: Path) -> bool:
    if not reference or "\x00" in reference or "\\" in reference or reference.startswith(("/", "~")) or ":" in reference:
        return False
    try:
        resolved = (source.parent / reference).resolve()
        # ".." is fine only when it names something that is really there, inside the repository.
        if ".." in reference.split("/") and not resolved.exists():
            return False
    except (OSError, RuntimeError):
        return False
    return resolved == repo or repo in resolved.parents


def _outside_include_hazards(language: str, source: Path, repo: Path) -> list[tuple[int, str]]:
    """(line, reason) for each include construct that may reach outside the repository."""
    if language not in {"rust", "c", "cpp"}:
        return []
    try:
        text = source.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [(1, "unreadable source")]
    # Read the text as written and again with comments removed: a comment can split a directive, and the
    # second pass can only add hazards, so a mistake in removing comments cannot hide one.
    find = _rust_hazards if language == "rust" else _c_hazards
    return sorted(set(find(text, source, repo)) | set(find(_without_comments(text), source, repo)))


def _line_numbers(text: str):
    """offset -> 1-based line, without rescanning the file for every directive."""
    breaks = [index for index, char in enumerate(text) if char == "\n"]
    return lambda offset: bisect_left(breaks, offset) + 1


def _rust_hazards(text: str, source: Path, repo: Path) -> list[tuple[int, str]]:
    hazards: list[tuple[int, str]] = []
    literal_spans = {m.start(): m.group(1) for m in _RUST_LITERAL_INCLUDE.finditer(text)}
    literal_spans.update({m.start(): m.group(1) for m in _RUST_LITERAL_PATH.finditer(text)})
    line_of = _line_numbers(text)
    for match in _RUST_INCLUDE.finditer(text):
        line = line_of(match.start())
        reference = literal_spans.get(match.start())
        if reference is None or not _path_stays_inside(reference, source, repo):
            hazards.append((line, "include path is not a plain relative path inside the repository"))
    return hazards


def _c_hazards(text: str, source: Path, repo: Path) -> list[tuple[int, str]]:
    hazards: list[tuple[int, str]] = []
    line_of = _line_numbers(text)
    for match in _C_INCLUDE.finditer(text):
        line = line_of(match.start())
        target = _C_INCLUDE_TARGET.match(match.group(2))
        if target is None:
            hazards.append((line, "include target is built by a macro"))
            continue
        quoted, angled = target.group(1), target.group(2)
        reference = quoted if quoted is not None else angled
        if reference.startswith("/") or "\\" in reference or ":" in reference or (angled is not None and ".." in reference.split("/")):
            hazards.append((line, "include path is absolute or leaves the repository"))
        elif quoted is not None and (".." in reference.split("/") or (source.parent / reference).exists()) \
                and not _path_stays_inside(reference, source, repo):
            hazards.append((line, "include resolves outside the repository"))
    return hazards


def _included_files(language: str, text: str) -> list[tuple[int, str]]:
    """(offset, path) for each literal include whose target the compiler reads as code."""
    if language == "rust":
        found = [m for m in _RUST_LITERAL_INCLUDE.finditer(text) if re.match(r"include\s*!", m.group(0))]
        found += list(_RUST_LITERAL_PATH.finditer(text))
        return [(m.start(), m.group(1)) for m in found]
    targets = ((m.start(), _C_INCLUDE_TARGET.match(m.group(2))) for m in _C_INCLUDE.finditer(text))
    return [(start, target.group(1)) for start, target in targets if target and target.group(1) is not None]


def _included_hazard(language: str, source: Path, repo: Path) -> tuple[int, str] | None:
    """A hazard in any repository file that `source` pulls in, whatever its extension."""
    seen: set[tuple[Path, Path]] = set()
    pending: list[tuple[Path, int]] = [(source, 0)]
    while pending:
        current, top_line = pending.pop()
        try:
            text = _without_comments(current.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return (top_line or 1, "an included file could not be read")
        line_of = _line_numbers(text)
        for start, reference in _included_files(language, text):
            # Resolve the directory but not the file name: the compiler looks up a symlinked header's own
            # includes beside the link, not beside its target.
            try:
                joined = current.parent / reference
                child = joined.parent.resolve() / joined.name
                real = child.resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            if (child, real) in seen or not real.is_file() or repo not in real.parents:
                continue
            line = top_line or line_of(start)
            if len(seen) >= _MAX_INCLUDE_CLOSURE:
                return (line, "too many included files to check")
            seen.add((child, real))
            if _outside_include_hazards(language, child, repo):
                return (line, "an included file reads outside the repository")
            pending.append((child, line))
    return None


def _leaves_repo(path: Path, repo: Path) -> bool:
    try:
        return repo not in path.resolve().parents
    except (OSError, RuntimeError):  # a link loop cannot be checked, so it is not trusted
        return True


_RUST_DYNAMIC_MOD = re.compile(
    r"\b(?:macro_rules|include|include_str|include_bytes)\s*!"
    r"|#\s*!?\s*\[\s*(?:r#)?(?:path|cfg_attr)\b"
    r"|\bmod\s+[^\s;{]+\s*\{"
)
_RUST_USE_KEYWORD = re.compile(r"\buse\b")
_RUST_INCLUDE_NAME = re.compile(r"\b(?:include|include_str|include_bytes)\b")


def _is_rust_ident_char(ch: str) -> bool:
    return ch == "_" or ch.isalnum() or unicodedata.category(ch).startswith("M")


def _contains_rust_ident(text: str, name: str) -> bool:
    if not name:
        return False
    start = 0
    while (pos := text.find(name, start)) != -1:
        before_ok = pos == 0 or not _is_rust_ident_char(text[pos - 1])
        end = pos + len(name)
        after_ok = end == len(text) or not _is_rust_ident_char(text[end])
        if before_ok and after_ok:
            return True
        start = pos + 1
    return False


def _imports_rust_include_macro(text: str) -> bool:
    for statement in text.split(";"):
        if _RUST_USE_KEYWORD.search(statement) and _RUST_INCLUDE_NAME.search(statement):
            return True
    return False


def _reachable_outside_dir(text: str, outside_dirs: list[Path]) -> Path | None:
    """Fail-closed check: return an outside-leaving directory link if Rust code could possibly reach it."""
    if not outside_dirs:
        return None
    if _RUST_DYNAMIC_MOD.search(text) or _imports_rust_include_macro(text):
        return outside_dirs[0]
    folded_text = unicodedata.normalize("NFC", text).casefold()
    for directory in outside_dirs:
        name = unicodedata.normalize("NFC", directory.name).casefold()
        if _contains_rust_ident(folded_text, name):
            return directory
    return None


def _unlisted_rust_hazard(repo: Path) -> tuple[Path, str] | None:
    """A hazard in any file `mod` could load. The inventory skips build, dist and the like; `rustc` does not."""
    files: list[Path] = []
    target_dirs: list[Path] = []
    outside_dirs: list[Path] = []
    for current, dirs, names in tree_walk.walk(repo, followlinks=False):
        here = Path(current)
        for name in list(dirs):
            child = here / name
            if name == ".git":
                dirs.remove(name)
            elif child.is_symlink() and _leaves_repo(child, repo):
                dirs.remove(name)
                outside_dirs.append(child)
            elif name == "target":  # cargo's output, read only if some module is called that
                dirs.remove(name)
                target_dirs.append(child)
        files.extend(here / name for name in names if name.endswith(".rs"))
        if len(files) > _MAX_RUST_MODULE_FILES:
            return repo, "too many Rust files to check"
    mod_target = re.compile(r"\bmod\s+target\b")
    for index, path in enumerate(files):
        if path.is_symlink() and _leaves_repo(path, repo):
            return path, "a module link leaves the repository"
        try:
            text = _without_comments(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return path, "unreadable source"
        if target_dirs and mod_target.search(text):
            for directory in target_dirs:
                files.extend(directory.rglob("*.rs"))
            target_dirs = []
        outside_dir = _reachable_outside_dir(text, outside_dirs)
        if outside_dir is not None:
            return outside_dir, "a directory link leaves the repository"
        if _outside_include_hazards("rust", path, repo) or _included_hazard("rust", path, repo):
            return path, "a module reads outside the repository"
    return None


def _drop_hazardous_sources(inventory: dict[str, list[Path]], repo: Path) -> list[dict]:
    findings: list[dict] = []
    for language, files in inventory.items():
        safe: list[Path] = []
        dropped = False
        for path in files:
            hazards = _outside_include_hazards(language, path, repo)
            if not hazards and language in {"c", "cpp", "rust"}:
                included = _included_hazard(language, path, repo)
                hazards = [included] if included else []
            if not hazards:
                safe.append(path)
                continue
            dropped = True
            line, reason = hazards[0]
            findings.append({
                "tool": "language_tools", "rule_id": _OUTSIDE_FINDING_ID, "severity": "major", "type": "security",
                "path": path.relative_to(repo).as_posix(), "line": line,
                "message": f"Compile-time include may read files outside the repository ({reason}); "
                           "the file was not passed to the compiler.",
                "hint": False,
            })
        if language == "rust" and safe and not dropped:
            unlisted = _unlisted_rust_hazard(repo)
            if unlisted:
                dropped = True
                findings.append({
                    "tool": "language_tools", "rule_id": _OUTSIDE_FINDING_ID, "severity": "major", "type": "security",
                    "path": unlisted[0].relative_to(repo).as_posix(), "line": 1,
                    "message": f"Compile-time include may read files outside the repository ({unlisted[1]}); "
                               "no Rust file was passed to the compiler.",
                    "hint": False,
                })
        # A Rust module file is pulled in by `mod`, so leaving it off the command line does not keep the
        # compiler away from it: compile none of the crate.
        inventory[language] = [] if dropped and language == "rust" else safe
    return findings


def _source_inventory(repo: Path) -> tuple[dict[str, list[Path]], list[str]]:

    excluded = excluded_dir_names(repo)
    result: dict[str, list[Path]] = {language: [] for language in _SOURCE_LANGUAGES}
    skipped: list[str] = []
    omitted_skips = 0
    total_files = 0

    def record_skip(message: str) -> None:
        nonlocal omitted_skips
        if len(skipped) < 100:
            skipped.append(message)
        else:
            omitted_skips += 1

    for current, dirs, files in os.walk(repo, followlinks=False):
        dirs.sort()
        files.sort()
        dirs[:] = [name for name in dirs if name not in excluded and not (Path(current) / name).is_symlink()]
        for name in files:
            path = Path(current) / name
            extension = path.suffix.lower()
            language_info = LANGUAGE_BY_EXTENSION.get(extension)
            if language_info is None or language_info[0] not in _SOURCE_LANGUAGES:
                continue
            if path.is_symlink():
                record_skip(f"{path.relative_to(repo).as_posix()}: symlinked source is not passed to language checkers")
                continue
            try:
                path.stat()
            except OSError:
                record_skip(f"{path.relative_to(repo).as_posix()}: source size could not be read")
                continue
            if total_files >= _MAX_FILES:
                record_skip(f"{path.relative_to(repo).as_posix()}: language checker inventory limit of {_MAX_FILES} source files reached")
                continue
            result[language_info[0]].append(path)
            total_files += 1
    if omitted_skips:
        skipped.append(f"{omitted_skips} additional language checker inventory skips omitted")
    return result, skipped


def _bounded_skips(skipped: list[str]) -> list[str]:
    visible = skipped[:100]
    omitted = len(skipped) - len(visible)
    if omitted:
        visible.append(f"{omitted} additional language checker skips omitted")
    return visible


def _numeric_version(path: Path) -> tuple[int, ...]:
    parts = re.findall(r"\d+", path.name)
    return tuple(int(part) for part in parts)


def _commands(language: str, files: list[Path], scratch: Path) -> list[tuple[str, list[str], dict[str, str]]]:
    paths = [str(path) for path in files]
    env = {"PYTHONDONTWRITEBYTECODE": "1", "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOSUMDB": "off", "CGO_ENABLED": "0"}
    if language == "python":
        config = scratch / "mypy.ini"
        config.write_text("[mypy]\nfollow_imports = skip\nignore_missing_imports = True\nno_incremental = True\n", encoding="utf-8")
        return [
            ("mypy", ["mypy", "--config-file", str(config), "--no-error-summary", *paths], env),
            ("ruff", ["ruff", "check", "--isolated", "--output-format", "json", *paths], env),
        ]
    if language in {"javascript", "typescript"}:
        commands = []
        eslint_files = [p for p in paths if Path(p).suffix.lower() in {".js", ".jsx", ".mjs", ".cjs"}]
        commands.append(("eslint", ["eslint", "--no-config-lookup", "--no-ignore", "--no-inline-config", "--format", "json", "--rule", "no-constant-binary-expression:error", *eslint_files], env))
        ts_files = [p for p in paths if Path(p).suffix.lower() in {".ts", ".tsx", ".mts", ".cts"}]
        if ts_files:
            commands.append(("tsc", ["tsc", "--strict", "--noEmit", "--skipLibCheck", "--noResolve", "--pretty", "false", *ts_files], env))
        return commands
    if language == "go":
        return [("go vet", ["go", "vet", *paths], env)]
    if language == "rust":
        common = ["--crate-type", "lib", "--emit", "metadata", "--cap-lints", "warn"]
        output = str(scratch / "rust.rmeta")
        return [
            ("rustc", ["rustc", *common, "-o", output, *paths], env),
            ("clippy", ["clippy-driver", *common, "-o", output, *paths], env),
        ]
    if language == "java":
        (scratch / "classes").mkdir(exist_ok=True)
        return [("javac", ["javac", "-proc:none", "-Xlint:all", "-d", str(scratch / "classes"), *paths], env)]
    if language == "kotlin":
        return [("kotlinc", ["kotlinc", "-Werror", "-d", str(scratch / "kotlin.jar"), *paths], env)]
    if language == "swift":
        cache = scratch / "swift-module-cache"
        cache.mkdir(exist_ok=True)
        return [("swiftc", ["swiftc", "-typecheck", "-warnings-as-errors", "-module-cache-path", str(cache), *paths], env)]
    if language == "ruby":
        config = scratch / "rubocop.yml"
        config.write_text("AllCops:\n  NewCops: disable\n", encoding="utf-8")
        return [("rubocop", ["rubocop", "--config", str(config), "--format", "json", *paths], env)]
    if language == "php":
        config = scratch / "phpstan.neon"
        config.write_text("parameters:\n  level: 5\n  paths: []\n", encoding="utf-8")
        return [("phpstan", ["phpstan", "analyse", "--debug", "--no-progress", "--configuration", str(config), "--error-format=json", *paths], env)]
    if language in {"c", "cpp"}:
        compiler = "clang++" if language == "cpp" else "clang"
        return [(compiler, [compiler, "-fsyntax-only", "-Wall", "-Wextra", "-Wpedantic", *paths], env)]
    if language == "csharp":
        dotnet = shutil.which("dotnet")
        if not dotnet:
            return []
        dotnet_root = Path(dotnet).resolve().parent
        compilers = sorted(
            (dotnet_root / "sdk").glob("*/Roslyn/bincore/csc.dll"),
            key=lambda path: _numeric_version(path.parents[2]),
            reverse=True,
        )
        reference_packs = sorted(
            (dotnet_root / "packs" / "Microsoft.NETCore.App.Ref").glob("*/ref/net*"),
            key=lambda path: (_numeric_version(path.parents[1]), _numeric_version(path)),
            reverse=True,
        )
        if not compilers or not reference_packs:
            return []
        references = sorted(reference_packs[0].glob("*.dll"))
        response = scratch / "csharp.rsp"
        # Quoted: the SDK lives under "C:\\Program Files\\dotnet" on Windows, and an unquoted space splits a
        # reference path in two, so csc failed on missing metadata files and never reached the sources.
        response.write_text(
            "\n".join([
                "/noconfig", "/nostdlib", "/warn:4", "/target:library",
                f'/out:"{scratch / "csharp.dll"}"',
                *[f'/reference:"{reference}"' for reference in references],
                *[f'"{path}"' for path in paths],
            ]),
            encoding="utf-8",
        )
        return [("csc", ["dotnet", "exec", str(compilers[0]), f"@{response}"], env)]
    return []


def _go_directory_commands(files: list[Path]) -> list[tuple[str, list[str], dict[str, str], Path]]:
    """Run package-level Go analyzers once per source directory, offline."""
    groups: dict[Path, list[Path]] = {}
    for source_path in files:
        groups.setdefault(source_path.parent, []).append(source_path)
    commands = []
    for directory, source_files in groups.items():
        commands.append(("go vet", ["go", "vet", *[path.name for path in source_files]], {
            "PYTHONDONTWRITEBYTECODE": "1", "GOTOOLCHAIN": "local", "GOPROXY": "off",
            "GOSUMDB": "off", "CGO_ENABLED": "0",
        }, directory))
        commands.append(("staticcheck", ["staticcheck", "-f", "json", "."], {
            "PYTHONDONTWRITEBYTECODE": "1", "GOTOOLCHAIN": "local", "GOPROXY": "off",
            "GOSUMDB": "off", "CGO_ENABLED": "0",
        }, directory))
    return commands


_DIAGNOSTIC_RE = re.compile(
    r"^(?P<path>.+?)\((?P<line>\d+)(?:,(?P<column>\d+))?\):\s*(?P<severity>error|warning|info)\s*(?P<code>[A-Z]+\d+)?\s*:?[ ]*(?P<message>.*)$|"
    r"^(?P<path2>.+?):(?P<line2>\d+)(?::(?P<column2>\d+))?:\s*(?P<severity2>error|warning|info):\s*(?P<message2>.*)$",
    re.I,
)


def _finding(repo: Path, path_raw: str, line: int, severity_raw: str, message: str, command_name: str, base_dir: Path | None = None) -> dict | None:
    try:
        diagnostic_path = Path(path_raw)
        if not diagnostic_path.is_absolute():
            diagnostic_path = (base_dir or repo) / diagnostic_path
        path = diagnostic_path.resolve().relative_to(repo.resolve()).as_posix()
    except (OSError, ValueError):
        return None
    return {
        "tool": "language_tools",
        "rule_id": command_name,
        "severity": "major" if severity_raw.lower() == "error" else "minor",
        "type": "bug",
        "path": path,
        "line": line,
        "message": message[:1000],
        # Tool outputs are advisory until the same public-repository
        # precision gate is established for these tool/rule pairs.
        "hint": True,
    }


def _parse_json_diagnostics(text: str, repo: Path, command_name: str, base_dir: Path | None = None) -> list[dict]:
    try:
        # PHPStan's --debug mode prints one line per rule and file before its
        # JSON report. Keep the tail so the bounded parser retains the report
        # even when a large repository produces more than the output budget.
        payload = text[-_MAX_OUTPUT_CHARS:] if command_name == "phpstan" else text[:_MAX_OUTPUT_CHARS]
        if command_name == "phpstan":
            marker = re.search(r'\{\s*"totals"\s*:', payload)
            if marker:
                data, _ = json.JSONDecoder().raw_decode(payload, marker.start())
            else:
                return []
        elif command_name == "staticcheck":
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                # Some Staticcheck releases format JSON as one object per
                # line; tolerate that stream format as well as a JSON array.
                data = []
                for line in payload.splitlines():
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict):
                        data.append(item)
        else:
            data = json.loads(payload)
    except (json.JSONDecodeError, RecursionError):
        return []
    findings = []
    entries = data if isinstance(data, list) else []
    if command_name == "eslint":
        entries = [
            {**message, "filename": report.get("filePath")}
            for report in entries
            if isinstance(report, dict)
            for message in report.get("messages", [])
            if isinstance(message, dict)
        ]
    if command_name == "rubocop" and isinstance(data, dict):
        entries = [
            {**offense, "filename": report.get("path")}
            for report in data.get("files", [])
            if isinstance(report, dict)
            for offense in report.get("offenses", [])
            if isinstance(offense, dict)
        ]
    if command_name == "phpstan" and isinstance(data, dict):
        entries = [
            {**message, "file": path}
            for path, details in (data.get("files") or {}).items()
            if isinstance(details, dict)
            for message in details.get("messages", [])
            if isinstance(message, dict)
        ]
    if command_name == "staticcheck" and isinstance(data, dict):
        entries = [data]
    for item in entries:
        if not isinstance(item, dict):
            continue
        if command_name in {"ruff", "eslint", "rubocop"}:
            path_raw = item.get("filename")
            if command_name == "ruff":
                location = item.get("location") or {}
                line = (location.get("row") or 0) if isinstance(location, dict) else 0
                message = item.get("message", "")
                severity = "warning"
            elif command_name == "eslint":
                line = item.get("line", 0)
                message = item.get("message", "")
                severity = "error" if item.get("severity") == 2 else "warning"
            else:
                location = item.get("location") or {}
                line = location.get("start_line", 0) if isinstance(location, dict) else 0
                message = item.get("message", "")
                severity = "error" if item.get("severity") in {"error", "fatal"} else "warning"
        elif command_name == "phpstan":
            path_raw = item.get("file")
            line = item.get("line", 0)
            message = item.get("message", "")
            severity = "error"
        else:
            position = item.get("position") or item.get("location") or {}
            path_raw = position.get("file") if isinstance(position, dict) else None
            line = position.get("line", 0) if isinstance(position, dict) else 0
            message = item.get("message", "")
            severity = item.get("severity", "warning")
        if isinstance(path_raw, str) and isinstance(line, int) and line > 0:
            rule_id = item.get("cop_name") if command_name == "rubocop" else command_name
            finding = _finding(repo, path_raw, line, str(severity), str(message), str(rule_id), base_dir)
            if finding:
                findings.append(finding)
    return findings


def _parse_diagnostics(text: str, repo: Path, command_name: str, base_dir: Path | None = None) -> list[dict]:
    if command_name in {"ruff", "eslint", "rubocop", "phpstan", "staticcheck"}:
        return _parse_json_diagnostics(text, repo, command_name, base_dir)
    findings = []
    active_rust_diagnostic: tuple[str, str] | None = None
    rust_findings = []
    for raw in text[:_MAX_OUTPUT_CHARS].splitlines():
        if command_name == "kotlinc":
            kotlin_match = re.match(
                r"^[ewi]:\s+(?P<path>.+?):\s+\((?P<line>\d+),\s*\d+\):\s*"
                r"(?P<severity>error|warning):\s*(?P<message>.*)$",
                raw,
                re.I,
            )
            if kotlin_match:
                raw_path = kotlin_match.group("path")
                if raw_path.startswith("file:"):
                    # url2pathname, not the bare URL path: on Windows file:///C:/x/Main.kt has the path
                    # /C:/x/Main.kt, which is not a usable Windows path; url2pathname also unquotes.
                    raw_path = url2pathname(urlsplit(raw_path).path)
                finding = _finding(
                    repo, raw_path, int(kotlin_match.group("line")),
                    kotlin_match.group("severity"), kotlin_match.group("message"),
                    command_name, base_dir,
                )
                if finding:
                    findings.append(finding)
                continue
        if command_name in {"rustc", "clippy"}:
            header = re.match(r"^(error|warning)(?:\[[^]]+\])?:\s*(.*)$", raw.strip())
            if header:
                active_rust_diagnostic = (header.group(1), header.group(2))
            position = re.match(r"^\s*-->\s+(.+?):(\d+):\d+", raw)
            if position and active_rust_diagnostic:
                finding = _finding(repo, position.group(1), int(position.group(2)), active_rust_diagnostic[0], active_rust_diagnostic[1], command_name, base_dir)
                if finding:
                    rust_findings.append(finding)
                active_rust_diagnostic = None
            continue
        match = _DIAGNOSTIC_RE.match(raw.strip())
        if match is None and command_name in {"go vet", "staticcheck"}:
            match = re.match(r"^(?:vet:\s*)?(?P<path>.+?):(?P<line>\d+)(?::\d+)?:\s*(?P<message>.+)$", raw.strip())
        if not match:
            continue
        groups = match.groupdict()
        path_raw = groups.get("path") or groups.get("path2")
        line = int(groups.get("line") or groups.get("line2"))
        severity_raw = (groups.get("severity") or groups.get("severity2") or "warning").lower()
        message = (groups.get("message") or groups.get("message2") or "").strip()
        finding = _finding(repo, path_raw, line, severity_raw, message, command_name, base_dir)
        if finding:
            findings.append(finding)
    return findings + rust_findings


def check_language_tools(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    inventory, inventory_skips = _source_inventory(repo)
    guard_findings = _drop_hazardous_sources(inventory, repo)
    if not any(inventory.values()) and not guard_findings:
        if inventory_skips:
            return {
                "checked": False,
                "reason": "; ".join(inventory_skips[:12]),
                "findings": [],
                "tools_skipped": _bounded_skips(inventory_skips),
            }
        return {"checked": True, "reason": None, "findings": [], "not_applicable": "no supported source files"}

    findings: list[dict] = list(guard_findings)
    commands_run: list[str] = []
    skipped: list[str] = list(inventory_skips)
    with tempfile.TemporaryDirectory(prefix="aletheore-language-tools-") as scratch_dir:
        scratch = Path(scratch_dir)
        for language, files in inventory.items():
            if not files:
                continue
            if language == "rust":
                language_commands = []
                for index, source_path in enumerate(files[:25]):
                    for label, argv, env in _commands(language, [source_path], scratch):
                        output_index = argv.index("-o") + 1
                        suffix = ".rmeta" if "--emit" in argv else ".out"
                        argv[output_index] = str(scratch / f"{language}-{index}-{label}{suffix}")
                        language_commands.append((label, argv, env, scratch))
                if len(files) > 25:
                    skipped.append("rust: bounded to first 25 source files")
            elif language == "go":
                language_commands = _go_directory_commands(files)
            else:
                language_commands = [(*command, scratch) for command in _commands(language, files, scratch)]
            if not language_commands:
                skipped.append(f"{language}: no isolated checker configured")
                continue
            for label, argv, extra_env, run_cwd in language_commands:
                executable = shutil.which(argv[0])
                if executable is None:
                    skipped.append(f"{language}: {label} not installed")
                    continue
                argv[0] = os.path.abspath(executable)
                environment = dict(os.environ)
                environment.update(extra_env)
                try:
                    result = subprocess.run(  # nosec B603 - PATH-resolved tool; argv list, shell=False
                        command_argv(*argv, cwd=run_cwd),
                        cwd=run_cwd,
                        env=environment,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=_TIMEOUT_SECONDS,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    skipped.append(f"{language}: {label} timed out after {_TIMEOUT_SECONDS}s")
                    continue
                except OSError as exc:
                    skipped.append(f"{language}: {label} failed to run ({type(exc).__name__})")
                    continue
                combined = (result.stdout or "") + "\n" + (result.stderr or "")
                parsed = _parse_diagnostics(combined, repo, label, run_cwd)
                if result.returncode != 0 and not parsed:
                    skipped.append(f"{language}: {label} exited {result.returncode} without parseable diagnostics")
                    continue
                commands_run.append(f"{language}:{label}")
                findings.extend(parsed)

    if not commands_run and not guard_findings:
        return {
            "checked": False,
            "reason": "; ".join(skipped[:12]) or "no compatible language checker installed",
            "findings": [],
            "tools_skipped": _bounded_skips(skipped),
        }
    return {
        "checked": True,
        "reason": None,
        "findings": findings,
        "tools_run": commands_run,
        "tools_skipped": _bounded_skips(skipped),
    }
