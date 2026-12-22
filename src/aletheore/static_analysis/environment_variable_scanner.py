"""Find environment variables used by source but absent from declared config, and vice versa.

The checks are intentionally advisory: indirection, generated settings and runtime-only
deployment configuration cannot be resolved reliably by a static repository scan.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from tree_sitter import Parser

from aletheore.call_edges import build_call_graph
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.graph_dataflow_edges import export_dataflow_edges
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

# Reads whose key is a local identifier are resolved only through exact graph
# argument bindings below. Keeping these separate from literal reads prevents
# a same-named variable in an unrelated function from becoming a guessed env
# variable. The patterns deliberately accept a simple identifier only.
_INDIRECT_READ_PATTERNS = {
    "python": _patterns(
        r"\bos\.(?:getenv|environ\.get)\s*\(\s*([A-Za-z_]\w*)\s*\)",
        r"\bos\.environ\s*\[\s*([A-Za-z_]\w*)\s*\]",
    ),
    "javascript": _patterns(r"\bprocess\.env\s*\[\s*([A-Za-z_]\w*)\s*\]"),
    "typescript": _patterns(r"\bprocess\.env\s*\[\s*([A-Za-z_]\w*)\s*\]"),
    "go": _patterns(r"\bos\.(?:Getenv|LookupEnv)\s*\(\s*([A-Za-z_]\w*)\s*\)"),
    "rust": _patterns(r"\b(?:std::)?env::(?:var|var_os)\s*\(\s*([A-Za-z_]\w*)\s*\)"),
    "java": _patterns(r"\bSystem\.getenv\s*\(\s*([A-Za-z_]\w*)\s*\)"),
    "kotlin": _patterns(r"\bSystem\.getenv\s*\(\s*([A-Za-z_]\w*)\s*\)"),
    "ruby": _patterns(r"\bENV\s*\.fetch\s*\(\s*([A-Za-z_]\w*)\s*\)", r"\bENV\s*\[\s*([A-Za-z_]\w*)\s*\]"),
    "php": _patterns(r"\bgetenv\s*\(\s*\$?([A-Za-z_]\w*)\s*\)", r"\$_ENV\s*\[\s*\$?([A-Za-z_]\w*)\s*\]"),
    "c": _patterns(r"\bgetenv\s*\(\s*([A-Za-z_]\w*)\s*\)"),
    "cpp": _patterns(r"\b(?:std::)?getenv\s*\(\s*([A-Za-z_]\w*)\s*\)"),
    "csharp": _patterns(r"\bEnvironment\.GetEnvironmentVariable\s*\(\s*([A-Za-z_]\w*)\s*\)"),
    "swift": _patterns(r"\bProcessInfo\.processInfo\.environment\s*\[\s*([A-Za-z_]\w*)\s*\]"),
}

_FUNCTION_NODES = {
    "python": {"function_definition", "async_function_definition"},
    "javascript": {"function_declaration", "generator_function_declaration", "method_definition", "function_expression", "arrow_function"},
    "typescript": {"function_declaration", "generator_function_declaration", "method_definition", "function_expression", "arrow_function"},
    "go": {"function_declaration", "method_declaration"},
    "rust": {"function_item"},
    "java": {"method_declaration", "constructor_declaration"},
    "kotlin": {"function_declaration", "secondary_constructor"},
    "ruby": {"method", "singleton_method"},
    "php": {"function_definition", "method_declaration"},
    "c": {"function_definition"},
    "cpp": {"function_definition"},
    "csharp": {"method_declaration", "constructor_declaration", "local_function_statement"},
    "swift": {"function_declaration", "init_declaration"},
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


def _literal_environment_name(expression: str) -> str | None:
    match = re.fullmatch(r"\s*(['\"`])([A-Z][A-Z0-9_]{1,127})\1\s*", expression)
    return match.group(2) if match else None


def _walk_nodes(node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _graph_indirect_reads(repo: Path, dynamic_files: dict[str, tuple[str, list[tuple[int, str]]]]) -> tuple[dict[str, list[tuple[str, int]]], list[str]]:
    """Resolve env-key parameters through exact graph bindings, never name-only calls."""
    if not dynamic_files:
        return {}, []
    languages = sorted({language for language, _reads in dynamic_files.values()})
    graph = build_call_graph(repo, languages)
    document = export_dataflow_edges(repo, graph, languages)
    parameter_values: dict[tuple[str, int, str], set[str]] = {}
    argument_edges = [
        edge for edge in document["edges"]
        if edge.get("kind") == "argument" and edge.get("status") == "exact"
        and isinstance(edge.get("from"), dict) and isinstance(edge.get("to"), dict)
    ]
    # Fixed-point propagation covers simple helper chains such as
    # read_env("TOKEN") -> wrapper(key) -> os.getenv(name). It does not
    # follow assignments, spreads, inferred calls, or ambiguous dispatch.
    converged = not argument_edges
    for _ in range(min(len(argument_edges) + 1, 64)):
        changed = False
        for edge in argument_edges:
            source = edge["from"]
            target = edge["to"]
            call = edge.get("call", {})
            if not all(isinstance(value, str) for value in (target.get("file"), target.get("parameter"), call.get("file"))):
                continue
            values: set[str] = set()
            literal = _literal_environment_name(str(source.get("expression", "")))
            if literal:
                values.add(literal)
            else:
                mentions = source.get("mentions", [])
                function_line = call.get("function_line")
                if isinstance(mentions, list) and len(mentions) == 1 and isinstance(function_line, int):
                    values.update(parameter_values.get((call["file"], function_line, mentions[0]), set()))
            key = (target["file"], int(target.get("line", 0)), target["parameter"])
            previous = parameter_values.setdefault(key, set())
            before = len(previous)
            previous.update(values)
            changed |= len(previous) != before
        if not changed:
            converged = True
            break

    reads: dict[str, list[tuple[str, int]]] = {}
    function_nodes = _FUNCTION_NODES
    targets: dict[str, dict[int, dict[str, set[str]]]] = {}
    for (path, function_line, parameter), values in parameter_values.items():
        if values:
            targets.setdefault(path, {}).setdefault(function_line, {}).setdefault(parameter, set()).update(values)

    skipped: list[str] = []
    for relative, candidates in dynamic_files.items():
        language, dynamic_reads = candidates
        dynamic_read_set = set(dynamic_reads)
        wanted = targets.get(relative, {})
        path = repo / relative
        try:
            source = path.read_bytes()
        except OSError:
            skipped.append(f"{relative}: could not read source while resolving indirect environment reads")
            continue
        language_spec = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if language_spec is None:
            continue
        parser = Parser()
        parser.language = language_spec[1]
        tree = parser.parse(source)
        frames: list[tuple[int, int, str]] = []
        for node in _walk_nodes(tree.root_node):
            if node.type in function_nodes.get(language, set()):
                frames.append((node.start_point[0] + 1, node.end_point[0] + 1,
                               source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")))
        seen_reads: set[tuple[int, str]] = set()
        unresolved_reads = 0
        for start_line, _end_line, body in frames:
            for pattern in _INDIRECT_READ_PATTERNS[language]:
                for match in pattern.finditer(body):
                    parameter = next((group for group in match.groups() if group), None)
                    if parameter is None:
                        continue
                    line = start_line + body.count("\n", 0, match.start())
                    candidate = (line, parameter)
                    if candidate not in dynamic_read_set:
                        continue
                    containing = [frame for frame in frames if frame[0] <= line <= frame[1]]
                    owner_line = min(containing, key=lambda frame: frame[1] - frame[0])[0] if containing else start_line
                    if candidate in seen_reads:
                        continue
                    seen_reads.add(candidate)
                    names = wanted.get(owner_line, {}).get(parameter, set())
                    if names:
                        for name in names:
                                reads.setdefault(name, []).append((relative, line))
                    else:
                        unresolved_reads += 1
        unresolved_reads += len(dynamic_read_set - seen_reads)
        if unresolved_reads:
            skipped.append(f"{relative}: {unresolved_reads} indirect environment read(s) had no exact static key binding")
    if not converged:
        skipped.append("indirect environment binding propagation reached its 64-round limit")
    for language in sorted(set(graph.failed_languages)):
        skipped.append(f"{language}: call graph failed; indirect environment reads were not expanded")
    if document["coverage"].get("failed_groups"):
        skipped.append("one or more language data-flow exports failed; some indirect environment reads may be missing")
    if document["coverage"].get("truncated"):
        skipped.append("data-flow edge export reached its record limit; some indirect environment reads may be missing")
    return reads, skipped


def check_environment_variables(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    files, tools_skipped = _walk_files(repo)
    reads: dict[str, list[tuple[str, int]]] = {}
    declarations: dict[str, list[tuple[str, int]]] = {}
    unused_declaration_candidates: dict[str, list[tuple[str, int]]] = {}
    dynamic_files: dict[str, tuple[str, list[tuple[int, str]]]] = {}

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
                for pattern in _INDIRECT_READ_PATTERNS.get(language, ()):
                    for match in pattern.finditer(line):
                        parameter = next((group for group in match.groups() if group), None)
                        if parameter:
                            language_reads = dynamic_files.setdefault(rel, (language, []))[1]
                            language_reads.append((line_number, parameter))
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

    indirect_reads, graph_skips = _graph_indirect_reads(repo, dynamic_files)
    for name, locations in indirect_reads.items():
        existing = set(reads.setdefault(name, []))
        for location in locations:
            if location not in existing:
                reads[name].append(location)
                existing.add(location)
    tools_skipped.extend(graph_skips)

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
