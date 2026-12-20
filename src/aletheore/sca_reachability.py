"""Attach conservative vulnerable-symbol reachability evidence to SCA findings.

OSV's Go database can name affected package symbols. For those advisories,
this module matches direct imported calls and uses Aletheore's own call graph
to check whether the caller is reachable from a Go main or a mapped route.
Other ecosystems and advisories without symbol metadata remain explicitly
unknown; reachability never suppresses the package advisory finding.
"""

from __future__ import annotations

import re
from collections import deque
from pathlib import Path

import tree_sitter_go
from tree_sitter import Language, Parser

from aletheore.call_edges.model import CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files

_MAX_GO_FILES = 20_000
_MAX_GO_FILE_BYTES = 2 * 1024 * 1024
_MAX_GRAPH_NODES = 100_000


def _ecosystem(finding: dict) -> str:
    return str(finding.get("ecosystem") or "").casefold()


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _go_function_name(node, source: bytes) -> str | None:
    name = node.child_by_field_name("name")
    if name is None:
        return None
    simple = _text(source, name)
    if node.type != "method_declaration":
        return simple
    receiver = node.child_by_field_name("receiver")
    if receiver is None:
        return simple
    match = re.search(r"(?:\*\s*)?([A-Za-z_]\w*)", _text(source, receiver))
    return f"{match.group(1)}.{simple}" if match else simple


def _go_external_calls(repo_path: Path) -> tuple[list[dict], list[dict], list[dict], set[str]]:
    parser = Parser(Language(tree_sitter_go.language()))
    calls: list[dict] = []
    functions: list[dict] = []
    scan_skips: list[dict] = []
    unresolved_imports: set[str] = set()
    go_files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".go":
            continue
        go_files_seen += 1
        if go_files_seen > _MAX_GO_FILES:
            scan_skips.append({"reason": f"Go source scan reached its {_MAX_GO_FILES}-file limit"})
            return calls, scan_skips, functions, unresolved_imports
        relative = path.relative_to(repo_path).as_posix()
        source = read_bytes_or_none(path, max_bytes=_MAX_GO_FILE_BYTES)
        if source is None:
            scan_skips.append({"path": relative, "reason": "Go source was unreadable or exceeded the analysis size limit"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            scan_skips.append({"path": relative, "reason": "Go source did not parse cleanly"})
            continue
        package_name = None
        package_clause = next((node for node in tree.root_node.named_children if node.type == "package_clause"), None)
        package_node = package_clause.named_children[-1] if package_clause and package_clause.named_children else None
        if package_node is not None:
            package_name = _text(source, package_node)
        imports: dict[str, str] = {}
        for node in tree.root_node.named_children:
            if node.type != "import_declaration":
                continue
            for spec in node.named_children:
                if spec.type != "import_spec":
                    continue
                import_path = spec.child_by_field_name("path")
                if import_path is None:
                    continue
                raw_path = _text(source, import_path)
                package_path = raw_path[1:-1]
                alias_node = spec.child_by_field_name("name")
                alias = _text(source, alias_node) if alias_node is not None else package_path.rsplit("/", 1)[-1]
                if alias_node is None or alias == ".":
                    # Go's declared package name need not equal the final path component.
                    # Keep absence unknown unless a qualified call positively matched.
                    unresolved_imports.add(package_path)
                if alias not in {"_", "."}:
                    imports[alias] = package_path

        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type not in {"function_declaration", "method_declaration"}:
                stack.extend(reversed(node.children))
                continue
            function_name = _go_function_name(node, source)
            if function_name is None:
                stack.extend(reversed(node.children))
                continue
            functions.append({
                "file": relative,
                "name": function_name,
                "line": node.start_point[0] + 1,
                "kind": node.type,
                "package": package_name,
            })
            body = node.child_by_field_name("body")
            if body is not None:
                work = [body]
                while work:
                    child = work.pop()
                    if child.type == "call_expression":
                        function = child.child_by_field_name("function")
                        if function is not None and function.type == "selector_expression":
                            operand = function.child_by_field_name("operand")
                            field = function.child_by_field_name("field")
                            if operand is not None and operand.type == "identifier" and field is not None:
                                alias = _text(source, operand)
                                if alias in imports:
                                    calls.append({
                                        "file": relative,
                                        "caller": function_name,
                                        "line": child.start_point[0] + 1,
                                        "package_path": imports[alias],
                                        "symbol": _text(source, field),
                                    })
                    work.extend(reversed(child.children))
    return calls, scan_skips, functions, unresolved_imports


def _reachable_functions(
    graph: CallGraph | None,
    functions: list[dict],
    endpoints: list[dict],
) -> tuple[set[tuple[str, str]], str | None]:
    if graph is None:
        return set(), "Aletheore call graph is unavailable"
    if "go" in getattr(graph, "failed_languages", ()):
        return set(), "Aletheore Go call-graph extraction failed"
    known = {(row["file"], row["name"]) for row in functions}
    adjacency: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for edge in graph.edges:
        source = (edge.caller_file, edge.caller)
        target = (edge.callee_file, edge.callee)
        if source in known and target in known:
            adjacency.setdefault(source, set()).add(target)
    roots = {
        (row["file"], row["name"])
        for row in functions
        if row.get("kind") == "function_declaration"
        and row.get("package") == "main"
        and row.get("name") == "main"
    }
    for endpoint in endpoints:
        if not isinstance(endpoint, dict):
            continue
        file_path, handler = endpoint.get("file"), endpoint.get("handler")
        if not isinstance(file_path, str) or not isinstance(handler, str):
            continue
        terminal = re.split(r"[.#:]", handler)[-1]
        route_matches = [
            node for node in known if node[0] == file_path and node[1].split(".")[-1] == terminal
        ]
        if len(route_matches) == 1:
            roots.add(route_matches[0])
    if not roots:
        return set(), "No Go main or uniquely mapped route handler was found as a graph root"
    reached = set(roots)
    pending = deque(roots)
    while pending and len(reached) <= _MAX_GRAPH_NODES:
        current = pending.popleft()
        for target in adjacency.get(current, ()):
            if target not in reached:
                reached.add(target)
                pending.append(target)
    if pending:
        return set(), f"Go SCA reachability exceeded its {_MAX_GRAPH_NODES}-node limit"
    return reached, None


def annotate_sca_reachability(
    result: dict,
    repo_path: Path,
    call_graph: CallGraph | None,
    endpoints: list[dict] | None = None,
) -> None:
    """Add Go vulnerable-symbol reachability while retaining every SCA finding."""
    findings = result.get("findings")
    if not isinstance(findings, list):
        return
    go_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "go"
        and isinstance(finding.get("go_affected_imports"), list)
    ]
    go_calls: list[dict] = []
    functions: list[dict] = []
    scan_skips: list[dict] = []
    unresolved_imports: set[str] = set()
    if go_findings:
        go_calls, scan_skips, functions, unresolved_imports = _go_external_calls(repo_path)
        reachable, graph_reason = _reachable_functions(call_graph, functions, endpoints or [])
        if not functions:
            graph_reason = graph_reason or "No parseable Go functions were found"
    else:
        reachable, graph_reason = set(), None

    for finding in findings:
        if not isinstance(finding, dict):
            continue
        if scan_skips and _ecosystem(finding) == "go":
            finding.setdefault("reachability_scan_skips", scan_skips[:20])
        affected = finding.get("go_affected_imports")
        if _ecosystem(finding) != "go" or not isinstance(affected, list):
            finding["reachability"] = {
                "status": "unknown",
                "basis": "the advisory does not provide Go vulnerable-symbol metadata",
            }
            continue
        matching_entries = [
            entry for entry in affected if isinstance(entry, dict)
            and entry.get("package") == finding.get("package") and isinstance(entry.get("path"), str)
        ]
        symbols = {
            (entry["path"], symbol)
            for entry in matching_entries
            for symbol in entry.get("symbols", []) if isinstance(symbol, str)
        }
        if not symbols:
            finding["reachability"] = {
                "status": "unknown",
                "basis": "the Go advisory has no usable affected-symbol list",
            }
            continue
        matched = [call for call in go_calls if (call["package_path"], call["symbol"]) in symbols]
        if matched and graph_reason is None:
            reached_calls = [call for call in matched if (call["file"], call["caller"]) in reachable]
            if reached_calls:
                platform_entries = [
                    entry for entry in matching_entries if entry.get("goos") or entry.get("goarch")
                ]
                finding["reachability"] = {
                    "status": "conditionally_reachable" if platform_entries else "reachable",
                    "basis": (
                        "affected Go symbol is called on a graph-reachable path, but advisory platform constraints need target configuration"
                        if platform_entries else
                        "Go OSV affected symbol is directly called from a function reachable through Aletheore's call graph"
                    ),
                    "calls": [{"path": call["file"], "line": call["line"], "symbol": call["symbol"]} for call in reached_calls[:10]],
                    **({"platform_constraints": [
                        {"goos": entry.get("goos", []), "goarch": entry.get("goarch", [])}
                        for entry in platform_entries
                    ]} if platform_entries else {}),
                }
            else:
                finding["reachability"] = {
                    "status": "referenced_unresolved",
                    "basis": "affected symbol call found, but no graph path from a known Go entry point was resolved",
                    "calls": [{"path": call["file"], "line": call["line"], "symbol": call["symbol"]} for call in matched[:10]],
                }
        elif not matched and graph_reason is None:
            if scan_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded Go source pass skipped files, so absence of a call cannot be established",
                }
            elif any(path in unresolved_imports for path, _ in symbols):
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "an affected Go package uses an inferred or dot-imported name, so absence of a direct call is inconclusive",
                }
            else:
                finding["reachability"] = {
                    "status": "no_static_reference",
                    "basis": "no direct imported call to an advisory-listed Go symbol was found; reflection and function-value dispatch are not modeled",
                }
        else:
            finding["reachability"] = {"status": "unknown", "basis": graph_reason or "Go symbol analysis was unavailable"}

