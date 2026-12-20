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
from tree_sitter import Language, Node, Parser

from aletheore.call_edges.model import CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files

_MAX_SOURCE_FILES = 20_000
_MAX_SOURCE_FILE_BYTES = 2 * 1024 * 1024
_MAX_GRAPH_NODES = 100_000
_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}


def _ecosystem(finding: dict) -> str:
    return str(finding.get("ecosystem") or "").casefold()


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _js_imported_packages(repo_path: Path) -> tuple[list[dict], list[dict], set[str]]:
    """Collect direct npm package calls and their enclosing local functions."""
    from .scanner import graph as graph_scanner

    calls: list[dict] = []
    skips: list[dict] = []
    uncertain_packages: set[str] = set()
    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix not in _JS_EXTENSIONS:
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_SOURCE_FILES:
            skips.append({"reason": f"JavaScript/TypeScript source scan reached its {_MAX_SOURCE_FILES}-file limit"})
            break
        source = read_bytes_or_none(path, max_bytes=_MAX_SOURCE_FILE_BYTES)
        if source is None:
            skips.append({"path": relative, "reason": "JavaScript/TypeScript source was unreadable or exceeded the analysis size limit"})
            continue
        language = graph_scanner.TSX_LANGUAGE if path.suffix == ".tsx" else (
            graph_scanner.TS_LANGUAGE if path.suffix in {".ts", ".mts", ".cts"} else
            graph_scanner.JS_LANGUAGE
        )
        tree = Parser(language).parse(source)
        if tree.root_node.has_error:
            skips.append({"path": relative, "reason": "JavaScript/TypeScript source did not parse cleanly"})
            continue

        bindings: dict[str, str] = {}

        def add_import(specifier_node: Node | None, locals_by_package: list[str]) -> None:
            if specifier_node is None:
                return
            specifier = _text(source, specifier_node).strip("\\\"'")
            if not specifier or specifier.startswith((".", "/", "#")):
                return
            package = "/".join(specifier.split("/")[:2]) if specifier.startswith("@") else specifier.split("/")[0]
            for local in locals_by_package:
                if local:
                    bindings[local] = package

        def package_for_specifier(specifier_node: Node | None) -> str | None:
            if specifier_node is None:
                return None
            specifier = _text(source, specifier_node).strip("\\\"'")
            if not specifier or specifier.startswith((".", "/", "#")):
                return None
            return "/".join(specifier.split("/")[:2]) if specifier.startswith("@") else specifier.split("/")[0]

        for top in tree.root_node.named_children:
            if top.type == "import_statement":
                clause = next((child for child in top.named_children if child.type == "import_clause"), None)
                locals_by_package: list[str] = []
                if clause is not None:
                    for child in clause.named_children:
                        if child.type == "identifier":
                            locals_by_package.append(_text(source, child))
                        elif child.type == "namespace_import":
                            locals_by_package.extend(_text(source, item) for item in child.named_children if item.type == "identifier")
                        elif child.type == "named_imports":
                            for item in child.named_children:
                                if item.type != "import_specifier":
                                    continue
                                alias = item.child_by_field_name("alias") or item.child_by_field_name("name")
                                if alias is not None:
                                    locals_by_package.append(_text(source, alias))
                source_specifier = top.child_by_field_name("source")
                add_import(source_specifier, locals_by_package)
                if not locals_by_package:
                    side_effect_package = package_for_specifier(source_specifier)
                    if side_effect_package:
                        uncertain_packages.add(side_effect_package)
            elif top.type in {"lexical_declaration", "variable_declaration"}:
                for declaration in top.named_children:
                    if declaration.type != "variable_declarator":
                        continue
                    value = declaration.child_by_field_name("value")
                    name = declaration.child_by_field_name("name")
                    if value is None or name is None or value.type != "call_expression":
                        continue
                    function = value.child_by_field_name("function")
                    args = value.child_by_field_name("arguments")
                    if function is None or _text(source, function) != "require" or args is None or not args.named_children:
                        continue
                    if name.type == "identifier":
                        add_import(args.named_children[0], [_text(source, name)])
                    elif name.type == "object_pattern":
                        locals_by_package = []
                        for item in name.named_children:
                            if item.type == "shorthand_property_identifier_pattern":
                                locals_by_package.append(_text(source, item))
                            elif item.type == "pair_pattern":
                                value_node = item.child_by_field_name("value")
                                if value_node is not None and value_node.type == "identifier":
                                    locals_by_package.append(_text(source, value_node))
                        add_import(args.named_children[0], locals_by_package)

        def enclosing_function(node: Node) -> tuple[str, Node] | None:
            current = node.parent
            while current is not None:
                if current.type in {"function_declaration", "method_definition", "function_expression", "arrow_function"}:
                    name_node = current.child_by_field_name("name")
                    if name_node is not None:
                        return _text(source, name_node), current
                    parent = current.parent
                    if parent is not None and parent.type == "variable_declarator":
                        variable = parent.child_by_field_name("name")
                        if variable is not None and variable.type == "identifier":
                            return _text(source, variable), current
                    return None
                current = current.parent
            return None

        def shadowed_in_function(local: str, function: Node) -> bool:
            params = function.child_by_field_name("parameters")
            work = [params] if params is not None else []
            while work:
                item = work.pop()
                if item.type == "identifier" and _text(source, item) == local:
                    return True
                work.extend(item.named_children)
            work = list(function.named_children)
            while work:
                item = work.pop()
                if item is not function and item.type in {"function_declaration", "function_expression", "arrow_function", "method_definition"}:
                    continue
                if item.type == "variable_declarator":
                    name = item.child_by_field_name("name")
                    if name is not None and name.type == "identifier" and _text(source, name) == local:
                        return True
                work.extend(item.named_children)
            return False

        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type == "call_expression":
                function = node.child_by_field_name("function")
                if function is not None:
                    local = _text(source, function)
                    args = node.child_by_field_name("arguments")
                    if local in {"import", "require"} and args is not None and args.named_children:
                        unresolved_package = package_for_specifier(args.named_children[0])
                        if unresolved_package:
                            uncertain_packages.add(unresolved_package)
                    if "." in local:
                        local = local.split(".", 1)[0].strip("() ")
                    package = bindings.get(local)
                    context = enclosing_function(node)
                    if package and context and not shadowed_in_function(local, context[1]):
                        calls.append({"file": relative, "caller": context[0], "line": node.start_point[0] + 1, "package": package})
            elif node.type == "identifier" and _text(source, node) in bindings:
                current = node.parent
                declaration = False
                while current is not None:
                    if current.type == "import_statement":
                        declaration = True
                        break
                    if current.type == "variable_declarator":
                        name = current.child_by_field_name("name")
                        declaration = name is not None and name.start_byte <= node.start_byte < name.end_byte
                        break
                    current = current.parent
                if not declaration:
                    uncertain_packages.add(bindings[_text(source, node)])
            stack.extend(reversed(node.named_children))
    return calls, skips, uncertain_packages


def _reachable_js_callers(
    graph: CallGraph | None,
    calls: list[dict],
    endpoints: list[dict],
) -> tuple[set[tuple[str, str]], str | None]:
    if graph is None:
        return set(), "Aletheore call graph is unavailable"
    if set(getattr(graph, "failed_languages", ())) & {"javascript", "typescript"}:
        return set(), "Aletheore JavaScript/TypeScript call-graph extraction failed"
    known = {(call["file"], call["caller"]) for call in calls}
    adjacency: dict[tuple[str, str], set[tuple[str, str]]] = {}
    graph_nodes: set[tuple[str, str]] = set(known)
    for edge in graph.edges:
        if edge.confidence != "resolved":
            continue
        source, target = (edge.caller_file, edge.caller), (edge.callee_file, edge.callee)
        graph_nodes.update((source, target))
        adjacency.setdefault(source, set()).add(target)
    roots: set[tuple[str, str]] = set()
    for endpoint in endpoints:
        if not isinstance(endpoint, dict):
            continue
        file_path, handler = endpoint.get("file"), endpoint.get("handler")
        if not isinstance(file_path, str) or not isinstance(handler, str):
            continue
        terminal = re.split(r"[.#:]", handler)[-1]
        matches = {node for node in graph_nodes if node[0] == file_path and node[1].split(".")[-1] == terminal}
        if len(matches) == 1:
            roots.update(matches)
    if not roots:
        return set(), "No uniquely mapped route handler was found as a graph root"
    reached = set(roots)
    pending = deque(roots)
    while pending and len(reached) <= _MAX_GRAPH_NODES:
        current = pending.popleft()
        for target in adjacency.get(current, ()):
            if target not in reached:
                reached.add(target)
                pending.append(target)
    if pending:
        return set(), f"JavaScript/TypeScript SCA reachability exceeded its {_MAX_GRAPH_NODES}-node limit"
    return reached, None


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
        if go_files_seen > _MAX_SOURCE_FILES:
            scan_skips.append({"reason": f"Go source scan reached its {_MAX_SOURCE_FILES}-file limit"})
            return calls, scan_skips, functions, unresolved_imports
        relative = path.relative_to(repo_path).as_posix()
        source = read_bytes_or_none(path, max_bytes=_MAX_SOURCE_FILE_BYTES)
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
        if edge.confidence != "resolved":
            continue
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

    npm_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "npm"
    ]
    npm_calls: list[dict] = []
    npm_skips: list[dict] = []
    if npm_findings:
        npm_calls, npm_skips, npm_uncertain_packages = _js_imported_packages(repo_path)
        npm_reachable, npm_graph_reason = _reachable_js_callers(call_graph, npm_calls, endpoints or [])
    else:
        npm_reachable, npm_graph_reason, npm_uncertain_packages = set(), None, set()

    for finding in findings:
        if not isinstance(finding, dict):
            continue
        if scan_skips and _ecosystem(finding) == "go":
            finding.setdefault("reachability_scan_skips", scan_skips[:20])
        if npm_skips and _ecosystem(finding) == "npm":
            finding.setdefault("reachability_scan_skips", npm_skips[:20])
        affected = finding.get("go_affected_imports")
        if _ecosystem(finding) == "npm":
            package_name = finding.get("package")
            matches = [call for call in npm_calls if call.get("package") == package_name]
            if matches and npm_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in npm_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct call through an npm package import or require is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a direct call through an npm package import or require was found, but no route-reachable graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": npm_graph_reason}
            elif npm_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded JavaScript/TypeScript source pass skipped files, so absence of a direct package call is inconclusive",
                }
            elif package_name in npm_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the npm package binding is used through dynamic import, computed dispatch, or an indirect value, outside the direct-call model",
                }
            elif npm_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": npm_graph_reason}
            else:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "no direct call through a matching npm import or require was found; dynamic imports and computed property dispatch are not modeled",
                }
            continue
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

