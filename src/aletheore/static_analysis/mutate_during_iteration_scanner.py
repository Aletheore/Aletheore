"""Native Python checks for structurally mutating a live dict or set iterator."""

from __future__ import annotations

import ast
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import _iter_source_files

_DICT_METHODS = {"pop", "popitem", "clear", "update", "setdefault"}
_SET_METHODS = {"add", "remove", "discard", "pop", "clear", "update", "difference_update", "intersection_update", "symmetric_difference_update"}
_SNAPSHOT_CALLS = {"list", "tuple", "set"}
_VIEW_METHODS = {"keys", "items", "values"}


def _target_name(node: ast.AST) -> str | None:
    """Return the simple name whose live container a loop traverses."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        owner = node.func.value
        if node.func.attr in _VIEW_METHODS and isinstance(owner, ast.Name):
            return owner.id
        if isinstance(node.func, ast.Name) and node.func.id in _SNAPSHOT_CALLS:
            return None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SNAPSHOT_CALLS:
        return None
    return None


def _aliases_before(scope: ast.AST, line: int) -> dict[str, str]:
    """Resolve simple local aliases as they stood when the loop began."""
    events: list[tuple[int, str, str | None]] = []
    parents = {child: node for node in ast.walk(scope) for child in ast.iter_child_nodes(node)}

    def belongs_here(node: ast.AST) -> bool:
        parent = parents.get(node)
        while parent is not None and parent is not scope:
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                return False
            parent = parents.get(parent)
        return parent is scope or node is scope

    for node in ast.walk(scope):
        if not belongs_here(node):
            continue
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        parent = parents.get(node)
        conditional = False
        while parent is not None and parent is not scope:
            if isinstance(parent, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith, ast.Match)):
                conditional = True
                break
            parent = parents.get(parent)
        if conditional:
            continue
        value = node.value
        if value is None:
            continue
        root = _target_name(value)
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                events.append((node.lineno, target.id, root))
    aliases: dict[str, str] = {}
    for event_line, name, root in sorted(events):
        if event_line > line:
            break
        if root is None:
            aliases.pop(name, None)
        else:
            aliases[name] = aliases.get(root, root)
    return aliases


def _iterated_target(loop: ast.For | ast.AsyncFor, aliases: dict[str, str]) -> str | None:
    iterable = loop.iter
    if isinstance(iterable, ast.Call) and isinstance(iterable.func, ast.Name) and iterable.func.id in _SNAPSHOT_CALLS:
        return None
    name = _target_name(iterable)
    return aliases.get(name, name) if name else None


def _mutations(loop: ast.For | ast.AsyncFor, target: str, aliases: dict[str, str]) -> list[tuple[int, str]]:
    findings: list[tuple[int, str]] = []
    pending = list(loop.body)
    while pending:
        node = pending.pop()
        if node is not loop and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Delete):
            for item in node.targets:
                if isinstance(item, ast.Subscript) and isinstance(item.value, ast.Name):
                    if aliases.get(item.value.id, item.value.id) == target:
                        findings.append((node.lineno, "delete a key or item"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            owner = aliases.get(node.func.value.id, node.func.value.id)
            if owner == target and node.func.attr in _DICT_METHODS | _SET_METHODS:
                findings.append((node.lineno, f"call {node.func.attr}()"))
        pending.extend(ast.iter_child_nodes(node))
    return sorted(set(findings))


def _scope_findings(scope: ast.AST, relative: str) -> list[dict]:
    findings: list[dict] = []
    parents = {child: node for node in ast.walk(scope) for child in ast.iter_child_nodes(node)}

    def belongs_here(node: ast.AST) -> bool:
        parent = parents.get(node)
        while parent is not None and parent is not scope:
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                return False
            parent = parents.get(parent)
        return parent is scope or node is scope

    loops = [node for node in ast.walk(scope) if belongs_here(node) and isinstance(node, (ast.For, ast.AsyncFor))]
    for loop in loops:
        aliases = _aliases_before(scope, loop.lineno)
        target = _iterated_target(loop, aliases)
        if target is None:
            continue
        for line, mutation in _mutations(loop, target, aliases):
            findings.append({
                "tool": "aletheore_mutate_during_iteration",
                "rule_id": "python-container-structurally-mutated-during-iteration",
                "rule_name": "Container structurally mutated during iteration",
                "severity": "warning",
                "type": "correctness",
                "category": "correctness",
                "confidence": "MEDIUM",
                "hint": True,
                "path": relative,
                "line": line,
                "message": (
                    f"This loop iterates a live container and {mutation} on the same container. "
                    "Python may raise RuntimeError or skip elements; iterate over a snapshot or apply changes after the loop."
                ),
            })
    return findings


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_text_or_none(path, errors="replace")
    if source is None:
        return [], "source file could not be read"
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"
    findings = _scope_findings(tree, relative)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            findings.extend(_scope_findings(node, relative))
    return findings, None


def check_mutate_during_iteration(repo_path: Path) -> dict:
    """Find structural changes to a dict or set traversed by the same loop."""
    from aletheore.file_cache import cached_per_file, code_version

    repo = Path(repo_path).resolve()
    jobs = [
        (path, path.relative_to(repo).as_posix())
        for path in _iter_source_files(repo)
        if path.suffix.lower() == ".py"
    ]

    def analyze_many(missing: list[tuple[Path, str]]) -> list[dict]:
        results = []
        for path, relative in missing:
            try:
                findings, reason = _analyze(path, relative)
                results.append({"findings": findings, "skip": reason})
            except Exception as exc:  # malformed repository input must not abort a scan
                results.append({"findings": [], "skip": f"analysis failed ({type(exc).__name__})"})
        return results

    per_file = cached_per_file(
        repo,
        "static_mutate_during_iteration",
        code_version(
            __file__,
            str(Path(__file__).parents[1] / "safe_io.py"),
            str(Path(__file__).parents[1] / "scanner" / "graph.py"),
            parses=True,
        ),
        jobs,
        analyze_many,
    )
    findings: list[dict] = []
    skipped: list[str] = []
    for (_path, relative), result in zip(jobs, per_file):
        if not isinstance(result, dict):
            skipped.append(f"{relative}: cached analysis result was malformed")
            continue
        file_findings = result.get("findings")
        if isinstance(file_findings, list):
            findings.extend(finding for finding in file_findings if isinstance(finding, dict))
        reason = result.get("skip")
        if isinstance(reason, str) and reason:
            skipped.append(f"{relative}: {reason}")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
