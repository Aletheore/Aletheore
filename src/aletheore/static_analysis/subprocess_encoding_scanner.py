"""Native portability checks for Python subprocess text mode without encoding."""

from __future__ import annotations

import ast
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import _iter_source_files

_SUBPROCESS_METHODS = {"run", "Popen", "check_output"}


def _imports(tree: ast.Module) -> tuple[set[str], dict[str, set[str]]]:
    modules = {"subprocess"}
    direct: dict[str, set[str]] = {name: set() for name in _SUBPROCESS_METHODS}
    for node in tree.body:
        if isinstance(node, ast.Import):
            modules.update(item.asname or item.name for item in node.names if item.name == "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            for item in node.names:
                if item.name in direct:
                    direct[item.name].add(item.asname or item.name)
    return modules, direct


def _enabled_text_mode(call: ast.Call) -> bool:
    return any(
        keyword.arg in {"text", "universal_newlines"}
        and isinstance(keyword.value, ast.Constant)
        and keyword.value.value is True
        for keyword in call.keywords
    )


def _supported_call(call: ast.Call, modules: set[str], direct: dict[str, set[str]]) -> bool:
    function = call.func
    if isinstance(function, ast.Attribute):
        return function.attr in _SUBPROCESS_METHODS and isinstance(function.value, ast.Name) and function.value.id in modules
    return isinstance(function, ast.Name) and any(function.id in names for names in direct.values())


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    modules, direct = _imports(tree)
    findings = []
    for node in (item for item in ast.walk(tree) if isinstance(item, ast.Call)):
        if not _supported_call(node, modules, direct) or not _enabled_text_mode(node):
            continue
        if any(keyword.arg == "encoding" for keyword in node.keywords):
            continue
        findings.append({
            "tool": "aletheore_subprocess_encoding",
            "rule_id": "python-subprocess-text-no-encoding",
            "rule_name": "Subprocess text mode has no explicit encoding",
            "severity": "warning",
            "type": "portability",
            "category": "portability",
            "confidence": "HIGH",
            "path": relative,
            "line": node.lineno,
            "message": (
                "Text-mode subprocess output uses the host's preferred encoding here. Pass encoding=\"utf-8\" "
                "(or the protocol's required encoding) so output is stable across machines."
            ),
        })
    return findings, None


def check_subprocess_encoding(repo_path: Path) -> dict:
    """Find subprocess text-mode calls that omit ``encoding``."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        if path.suffix.lower() != ".py":
            continue
        relative = path.relative_to(repo).as_posix()
        try:
            file_findings, reason = _analyze(path, relative)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: subprocess-encoding analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
