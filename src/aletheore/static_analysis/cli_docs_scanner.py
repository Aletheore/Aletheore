"""Find obsolete Aletheore commands and options in first-party shell docs."""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

from aletheore.static_analysis._exclusions import excluded_dir_names

_MAX_DOC_FILES = 1_000
_MAX_DOC_BYTES = 512_000
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_SHELL_FENCES = {"bash", "sh", "shell", "zsh", "console", "terminal"}
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _walk_docs(repo: Path) -> tuple[list[Path], list[str]]:
    docs: list[Path] = []
    skipped: list[str] = []
    total_bytes = 0
    readme = repo / "README.md"
    if readme.is_file() and not readme.is_symlink():
        try:
            size = readme.stat().st_size
        except OSError:
            skipped.append("README.md: could not stat documentation file")
        else:
            if size <= _MAX_DOC_BYTES:
                docs.append(readme)
                total_bytes += size
            else:
                skipped.append("README.md: exceeds the per-file documentation scan limit")
    docs_root = repo / "docs"
    if not docs_root.is_dir() or docs_root.is_symlink():
        return docs, skipped
    excluded = excluded_dir_names(repo)

    def mark_skipped(path: Path, reason: str) -> None:
        if len(skipped) < 100:
            skipped.append(f"{path.relative_to(repo).as_posix()}: {reason}")

    for current, dirs, names in os.walk(docs_root, followlinks=False):
        dirs[:] = [name for name in dirs if name not in excluded and not (Path(current) / name).is_symlink()]
        for name in sorted(names):
            path = Path(current) / name
            if path.suffix.lower() != ".md" or path.is_symlink():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                mark_skipped(path, "could not stat documentation file")
                continue
            if size > _MAX_DOC_BYTES:
                mark_skipped(path, "exceeds the per-file documentation scan limit")
                continue
            if len(docs) >= _MAX_DOC_FILES:
                mark_skipped(path, "documentation file count limit reached")
                continue
            if total_bytes + size > _MAX_TOTAL_BYTES:
                mark_skipped(path, "total documentation byte limit reached")
                continue
            docs.append(path)
            total_bytes += size
    return sorted(set(docs)), skipped


def _cli_specs() -> dict[tuple[str, ...], set[str]]:
    """Return command paths and inherited long flags from the live Typer app.

    Duck-typed on purpose: newer Typer releases build commands on their own vendored copy of Click, so an
    ``isinstance`` check against ``click.core.Group``/``Option`` silently matches nothing and every example
    would look unverifiable."""
    from typer.main import get_command

    from aletheore.cli import app

    root = get_command(app)
    specs: dict[tuple[str, ...], set[str]] = {}

    def visit(command, path: tuple[str, ...], inherited: set[str]) -> None:
        flags = set(inherited)
        for param in getattr(command, "params", []):
            if getattr(param, "param_type_name", None) == "option":
                options = (*getattr(param, "opts", ()), *getattr(param, "secondary_opts", ()))
                flags.update(option for option in options if option.startswith("--"))
        if isinstance(getattr(command, "commands", None), dict):
            for name, child in sorted(command.commands.items()):
                visit(child, (*path, name), flags)
        elif path:
            specs[path] = flags

    visit(root, (), set())
    return specs


def _cli_invocation(line: str) -> list[str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", "//")):
        return None
    if stripped.startswith(("$ ", "> ")):
        stripped = stripped[2:].lstrip()
    try:
        tokens = shlex.split(stripped, comments=True, posix=True)
    except ValueError:
        return None
    while tokens and _ENV_ASSIGNMENT.match(tokens[0]):
        tokens.pop(0)
    if not tokens:
        return None
    if tokens[0] in {"uv", "poetry", "pipenv"} and len(tokens) >= 3 and tokens[1] == "run":
        tokens = tokens[2:]
    if tokens and Path(tokens[0]).name in {"python", "python3", "pypy", "pypy3"}:
        if len(tokens) < 4 or tokens[1:3] != ["-m", "aletheore"]:
            return None
        tokens = ["aletheore", *tokens[3:]]
    if not tokens or Path(tokens[0]).name not in {"aletheore", "aletheore.exe"}:
        return None
    return tokens[1:]


def _examples(path: Path, repo: Path) -> list[tuple[int, list[str]]]:
    try:
        with path.open("rb") as source:
            raw = source.read(_MAX_DOC_BYTES + 1)
    except OSError:
        return []
    if len(raw) > _MAX_DOC_BYTES:
        return []
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    rel_path = path.relative_to(repo).as_posix()
    in_fence = False
    in_shell = False
    output = []
    i = 0
    while i < len(lines):
        fence = re.match(r"^\s*(`{3,}|~{3,})\s*([^\s`]*)", lines[i])
        if fence:
            if in_fence:
                in_fence = False
                in_shell = False
            else:
                in_fence = True
                language = fence.group(2).lower()
                in_shell = language in _SHELL_FENCES
            i += 1
            continue
        if not in_shell:
            if not in_fence:
                for example in re.findall(r"`([^`]+)`", lines[i]):
                    tokens = _cli_invocation(example)
                    if tokens is not None:
                        output.append((i + 1, tokens))
            i += 1
            continue
        start = i
        command = lines[i].strip()
        while command.endswith("\\") and i + 1 < len(lines):
            i += 1
            command = command[:-1] + " " + lines[i].strip()
        tokens = _cli_invocation(command)
        if tokens is not None:
            output.append((start + 1, tokens))
        i += 1
    return output


def check_cli_docs(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    specs = _cli_specs()
    if not specs:
        return {"checked": False, "reason": "could not inspect the installed CLI command tree", "findings": []}
    findings = []
    top_level_paths = {path[0] for path in specs}
    top_level_groups = {path[0] for path in specs if len(path) > 1}
    root_flags = (set.intersection(*(set(flags) for flags in specs.values())) if specs else set()) | {"--help"}
    docs, tools_skipped = _walk_docs(repo)
    for path in docs:
        for line, tokens in _examples(path, repo):
            command_path: tuple[str, ...] | None = None
            command_end = 0
            for end in range(1, len(tokens) + 1):
                candidate = tuple(tokens[:end])
                if candidate in specs:
                    command_path, command_end = candidate, end
                if tokens[end - 1].startswith("-"):
                    break
            if command_path is None:
                if tokens and tokens[0].startswith("-"):
                    for token in tokens:
                        if token.startswith("--") and token.split("=", 1)[0] not in root_flags:
                            flag = token.split("=", 1)[0]
                            findings.append({
                                "tool": "cli_docs",
                                "rule_id": "cli-option-missing",
                                "severity": "minor",
                                "type": "bug",
                                "path": path.relative_to(repo).as_posix(),
                                "line": line,
                                "message": f"Documented option '{flag}' is not available for the Aletheore CLI.",
                                "hint": True,
                            })
                    continue
                unknown_root = bool(tokens) and tokens[0] not in top_level_paths
                unknown_subcommand = (
                    len(tokens) > 1
                    and tokens[0] in top_level_groups
                    and not tokens[1].startswith("-")
                    and not any(spec[:2] == tuple(tokens[:2]) for spec in specs)
                )
                if unknown_root or unknown_subcommand:
                    command = " ".join(tokens[:2] if unknown_subcommand else tokens[:1])
                    findings.append({
                        "tool": "cli_docs",
                        "rule_id": "cli-command-missing",
                        "severity": "minor",
                        "type": "bug",
                        "path": path.relative_to(repo).as_posix(),
                        "line": line,
                        "message": f"Documented Aletheore command '{command}' is not present in the CLI.",
                        "hint": True,
                    })
                continue
            valid_flags = specs[command_path]
            for token in tokens[command_end:]:
                if not token.startswith("--"):
                    continue
                flag = token.split("=", 1)[0]
                if flag not in valid_flags:
                    findings.append({
                        "tool": "cli_docs",
                        "rule_id": "cli-option-missing",
                        "severity": "minor",
                        "type": "bug",
                        "path": path.relative_to(repo).as_posix(),
                        "line": line,
                        "message": f"Documented option '{flag}' is not available for 'aletheore {' '.join(command_path)}'.",
                        "hint": True,
                    })
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": tools_skipped}
