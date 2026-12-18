"""Find environment variables used by source but absent from declared config, and vice versa.

The checks are intentionally advisory: indirection, generated settings and runtime-only
deployment configuration cannot be resolved reliably by a static repository scan.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis._exclusions import excluded_dir_names

_MAX_FILES = 2_000
_MAX_FILE_BYTES = 256_000
_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_NAME = r"([A-Z][A-Z0-9_]{1,127})"
def _patterns(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern.replace("{NAME}", _NAME)) for pattern in patterns)


_READ_PATTERNS = {
    "python": _patterns(
        r"\bos\.(?:getenv|environ\.get)\s*\(\s*['\"]{NAME}",
        r"\bos\.environ\s*\[\s*['\"]{NAME}['\"]\s*\]",
    ),
    "javascript": _patterns(
        r"\bprocess\.env\s*(?:\.\s*{NAME}|\[\s*['\"]{NAME}['\"]\s*\])",
    ),
    "typescript": _patterns(
        r"\bprocess\.env\s*(?:\.\s*{NAME}|\[\s*['\"]{NAME}['\"]\s*\])",
    ),
    "go": _patterns(r"\bos\.(?:Getenv|LookupEnv)\s*\(\s*['\"]{NAME}"),
    "rust": _patterns(r"\b(?:std::)?env::(?:var|var_os)\s*\(\s*['\"]{NAME}"),
    "java": _patterns(r"\bSystem\.getenv\s*\(\s*['\"]{NAME}"),
    "kotlin": _patterns(r"\bSystem\.getenv\s*\(\s*['\"]{NAME}"),
    "ruby": _patterns(
        r"\bENV\s*\.fetch\s*\(\s*['\"]{NAME}",
        r"\bENV\s*\[\s*['\"]{NAME}['\"]\s*\]",
    ),
    "php": _patterns(
        r"\bgetenv\s*\(\s*['\"]{NAME}",
        r"\$_ENV\s*\[\s*['\"]{NAME}['\"]\s*\]",
    ),
    "c": _patterns(r"\bgetenv\s*\(\s*['\"]{NAME}"),
    "cpp": _patterns(r"\b(?:std::)?getenv\s*\(\s*['\"]{NAME}"),
    "csharp": _patterns(r"\bEnvironment\.GetEnvironmentVariable\s*\(\s*['\"]{NAME}"),
    "swift": _patterns(r"\bProcessInfo\.processInfo\.environment\s*\[\s*['\"]{NAME}['\"]\s*\]"),
}
_DECLARATION_LINE = re.compile(r"^\s*(?:export\s+)?" + _NAME + r"\s*(?:=|:)\s*")
_DOCKER_DECLARATION = re.compile(r"^\s*(?:ARG|ENV)\s+" + _NAME + r"(?:\s|=|$)", re.IGNORECASE)
_DOC_DECLARATION = re.compile(r"\b(?:environment variable|env(?:ironment)? var(?:iable)?)\s+[`'\"]?" + _NAME, re.IGNORECASE)


def _is_declaration_file(path: Path, repo: Path) -> bool:
    name = path.name.lower()
    if name in {".env.example", ".env.sample", ".env.template", ".env.dist", ".env.defaults"}:
        return True
    if name.startswith(".env.") and any(part in name for part in ("example", "sample", "template", "dist", "defaults")):
        return True
    if name in {"dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"}:
        return True
    if path.suffix.lower() not in {".md", ".markdown", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".sh", ".tf", ".json"}:
        return False
    rel = path.relative_to(repo).as_posix().lower()
    return (
        rel == "readme.md"
        or rel.startswith(("docs/", "deploy/", "deployment/", "config/", ".github/workflows/"))
        or "docker-compose" in name
        or name in {"render.yaml", "fly.toml", "vercel.json", "netlify.toml", "app.yaml"}
    )


def _is_env_template(path: Path) -> bool:
    name = path.name.lower()
    return name in {".env.example", ".env.sample", ".env.template", ".env.dist", ".env.defaults"} or (
        name.startswith(".env.")
        and any(part in name for part in ("example", "sample", "template", "dist", "defaults"))
    )


def _config_declarations(path: Path, text: str) -> list[tuple[str, int]]:
    """Extract only recognizable runtime env declarations, not arbitrary uppercase YAML keys."""
    declarations: list[tuple[str, int]] = []
    if _is_env_template(path):
        for line_number, line in enumerate(text.splitlines(), 1):
            match = _DECLARATION_LINE.match(line)
            if match:
                declarations.append((match.group(1), line_number))
        return declarations
    if path.name.lower() == "dockerfile":
        for line_number, line in enumerate(text.splitlines(), 1):
            match = _DOCKER_DECLARATION.match(line)
            if match:
                declarations.append((match.group(1), line_number))
        return declarations

    # Compose/Kubernetes/deployment YAML uses explicit env/environment blocks.
    # Do not interpret unrelated keys such as workflow matrix BRANCHES as env vars.
    env_indent: int | None = None
    for line_number, line in enumerate(text.splitlines(), 1):
        header = re.match(r"^(\s*)(?:environment|env)\s*:\s*(?:#.*)?$", line)
        if header:
            env_indent = len(header.group(1).expandtabs(8))
            continue
        if env_indent is None or not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        indent = len(line[:indent].expandtabs(8))
        if indent <= env_indent:
            env_indent = None
            continue
        match = re.match(r"^\s*(?:-\s*(?:name\s*:\s*)?)?" + _NAME + r"\s*(?:=|:)\s*", line)
        if match:
            declarations.append((match.group(1), line_number))
    return declarations


def _is_documentation(path: Path, repo: Path) -> bool:
    rel = path.relative_to(repo).as_posix().lower()
    return path.suffix.lower() in {".md", ".markdown"} and (
        rel == "readme.md" or rel.startswith("docs/")
    )


def _walk_files(repo: Path) -> tuple[list[Path], list[str]]:
    excluded = excluded_dir_names(repo)
    paths: list[Path] = []
    skipped: list[str] = []
    total_bytes = 0
    for current, dirs, names in os.walk(repo, followlinks=False):
        dirs[:] = [name for name in dirs if name not in excluded and not (Path(current) / name).is_symlink()]
        for name in sorted(names):
            path = Path(current) / name
            if path.is_symlink():
                continue
            if path.suffix.lower() not in LANGUAGE_BY_EXTENSION and not _is_declaration_file(path, repo):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                skipped.append(f"{path.relative_to(repo).as_posix()}: could not stat file")
                continue
            if size > _MAX_FILE_BYTES:
                skipped.append(f"{path.relative_to(repo).as_posix()}: exceeds environment scan file limit")
                continue
            if len(paths) >= _MAX_FILES or total_bytes + size > _MAX_TOTAL_BYTES:
                skipped.append(f"{path.relative_to(repo).as_posix()}: environment scan inventory limit reached")
                return paths, skipped[:100]
            paths.append(path)
            total_bytes += size
    return paths, skipped[:100]


def _read_text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8", errors="strict")
    except (OSError, UnicodeDecodeError):
        return None


def check_environment_variables(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    files, tools_skipped = _walk_files(repo)
    reads: dict[str, list[tuple[str, int]]] = {}
    declarations: dict[str, list[tuple[str, int]]] = {}
    unused_declaration_candidates: dict[str, list[tuple[str, int]]] = {}

    for path in files:
        text = _read_text(path)
        rel = path.relative_to(repo).as_posix()
        if text is None:
            tools_skipped.append(f"{rel}: could not decode UTF-8 or read file")
            continue
        source_file = path.suffix.lower() in LANGUAGE_BY_EXTENSION
        declaration_file = _is_declaration_file(path, repo)
        for line_number, line in enumerate(text.splitlines(), 1):
            if source_file:
                language = LANGUAGE_BY_EXTENSION[path.suffix.lower()][0]
                for pattern in _READ_PATTERNS.get(language, ()):
                    for match in pattern.finditer(line):
                        name = next((group for group in match.groups() if group), None)
                        if name:
                            reads.setdefault(name, []).append((rel, line_number))
        if declaration_file:
            for name, line_number in _config_declarations(path, text):
                normalized = name.upper()
                declarations.setdefault(normalized, []).append((rel, line_number))
                if _is_env_template(path):
                    unused_declaration_candidates.setdefault(normalized, []).append((rel, line_number))
            if _is_documentation(path, repo):
                for line_number, line in enumerate(text.splitlines(), 1):
                    for match in _DOC_DECLARATION.finditer(line):
                        declarations.setdefault(match.group(1).upper(), []).append((rel, line_number))

    findings = []
    for name, locations in sorted(reads.items()):
        if name not in declarations:
            for rel, line in locations:
                findings.append({
                    "tool": "environment_variables",
                    "rule_id": "environment-variable-undeclared",
                    "severity": "minor",
                    "type": "bug",
                    "path": rel,
                    "line": line,
                    "message": f"Environment variable {name} is read here but was not found in the repository's example, documentation, or deployment configuration.",
                    "hint": True,
                })
    for name, locations in sorted(unused_declaration_candidates.items()):
        if name not in reads:
            for rel, line in locations:
                findings.append({
                    "tool": "environment_variables",
                    "rule_id": "environment-variable-unused-declaration",
                    "severity": "minor",
                    "type": "bug",
                    "path": rel,
                    "line": line,
                    "message": f"Environment variable {name} is declared here but no supported source read was found.",
                    "hint": True,
                })
    return {"checked": True, "findings": findings, "tools_skipped": tools_skipped}

