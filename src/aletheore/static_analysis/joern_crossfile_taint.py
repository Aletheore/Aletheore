"""Conservative cross-file taint extraction from Joern's exported CPG CSV.

This first model is intentionally narrow: Python request query/form values and
Flask/FastAPI/Django handler parameters to the SQL text argument of execute-
style calls. Results remain hints until the model has held-out precision
evidence.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict, deque
from pathlib import Path

_MAX_CPG_NODES = 1_000_000
_MAX_FLOW_PATHS = 500
_PYTHON_REQUEST_SOURCE = re.compile(
    r"\b(?:request|req)\.(?:args|form|values|GET|POST|query_params|path_params)\b"
    r"|\b(?:request|req)\.get_json\s*\("
)
_PYTHON_SQL_SINK_NAMES = {"execute", "executemany", "raw"}
_PYTHON_ROUTE_DECORATOR = re.compile(r"@\s*[\w.]+\.(?:route|get|post|put|patch|delete|api_route)\s*\(")
_PYTHON_ROUTE_PARAMETER = re.compile(r"(?:<(?:(?:\w+):)?(?P<flask>\w+)>|\{(?P<fastapi>\w+)\})")


def _rows(data_path: Path, header_path: Path):
    """Read Joern's Neo4j CSV pair without assuming property order."""
    if not data_path.exists() or not header_path.exists():
        return
    header = header_path.read_text(encoding="utf-8")
    data = data_path.read_text(encoding="utf-8")
    yield from csv.DictReader(io.StringIO(header + data))


def _property_name(name: str) -> str:
    return re.sub(r":(?:string|int|boolean)$", "", name)


def extract_python_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Return source-to-SQL-argument paths proved by Joern's CPG edges.

    Intraprocedural REACHING_DEF edges are combined with argument-to-formal
    parameter edges only for a uniquely resolved internal method and matching
    parameter index. Ambiguous calls are left unlinked.
    """
    nodes: dict[str, dict] = {}
    edge_rows: dict[str, list[tuple[str, str]]] = defaultdict(list)
    arguments: dict[str, list[str]] = defaultdict(list)

    for data_path in export_dir.rglob("nodes_*_data.csv"):
        header_path = data_path.with_name(data_path.name.replace("_data.csv", "_header.csv"))
        for raw in _rows(data_path, header_path) or ():
            node_id = raw.get(":ID")
            if not node_id:
                continue
            if len(nodes) >= _MAX_CPG_NODES and node_id not in nodes:
                return []
            node = {_property_name(key): value for key, value in raw.items()}
            nodes.setdefault(node_id, node)

    if not nodes:
        return []

    for edge_type in ("REACHING_DEF", "AST"):
        for data_path in export_dir.rglob(f"edges_{edge_type}_data.csv"):
            header_path = data_path.with_name(f"edges_{edge_type}_header.csv")
            for row in _rows(data_path, header_path) or ():
                start, end = row.get(":START_ID"), row.get(":END_ID")
                if start and end:
                    edge_rows[edge_type].append((start, end))
    for data_path in export_dir.rglob("edges_ARGUMENT_data.csv"):
        header_path = data_path.with_name("edges_ARGUMENT_header.csv")
        for row in _rows(data_path, header_path) or ():
            start, end = row.get(":START_ID"), row.get(":END_ID")
            if start and end:
                arguments[start].append(end)

    methods_by_full_name: dict[str, set[str]] = defaultdict(set)
    formal_by_method: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for node_id, node in nodes.items():
        if node.get(":LABEL") == "METHOD" and node.get("FULL_NAME"):
            methods_by_full_name[node["FULL_NAME"]].add(node_id)
    parameters_for_method: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for start, end in edge_rows["AST"]:
        parent, child = nodes.get(start, {}), nodes.get(end, {})
        if parent.get(":LABEL") == "METHOD" and child.get(":LABEL") == "METHOD_PARAMETER_IN":
            try:
                index = int(child.get("INDEX", "0"))
            except ValueError:
                continue
            formal_by_method[parent.get("FULL_NAME", "")].append((index, end))
            parameters_for_method[start].append((index, end))
    for full_name in formal_by_method:
        formal_by_method[full_name] = sorted(set(formal_by_method[full_name]))

    ast_children: dict[str, list[str]] = defaultdict(list)
    for parent, child in edge_rows["AST"]:
        ast_children[parent].append(child)

    cross_file_edges: list[tuple[str, str]] = []
    for call_id, call in nodes.items():
        if call.get(":LABEL") != "CALL":
            continue
        full_name = call.get("METHOD_FULL_NAME", "")
        if len(methods_by_full_name.get(full_name, ())) != 1:
            continue
        formal = formal_by_method.get(full_name, [])
        if not formal:
            continue
        for argument_id in set(arguments.get(call_id, ())):
            try:
                index = int(nodes.get(argument_id, {}).get("ARGUMENT_INDEX", "0"))
            except ValueError:
                continue
            matching = [parameter_id for parameter_index, parameter_id in formal if parameter_index == index]
            if len(matching) == 1:
                cross_file_edges.append((argument_id, matching[0]))

    reverse_adjacency: dict[str, list[str]] = defaultdict(list)
    for start, end in (*edge_rows["REACHING_DEF"], *cross_file_edges):
        reverse_adjacency[end].append(start)

    sources = [
        node_id for node_id, node in nodes.items()
        if node.get(":LABEL") == "CALL"
        and _PYTHON_REQUEST_SOURCE.search(node.get("CODE", ""))
        and (
            node.get("NAME", "").casefold() in {"get", "get_json", "post", "query", "param"}
            or node.get("METHOD_FULL_NAME", "").startswith("<operator>.fieldAccess")
            or node.get("METHOD_FULL_NAME", "").startswith("<operator>.indexAccess")
        )
    ]
    # Join route declarations to Joern's formal parameters. Joern's Python
    # frontend does not classify framework parameters as sources, so derive
    # this narrow bit from the source decorator/signature and let the existing
    # CPG reaching-definition edges prove whether the value reaches a sink.
    source_text_cache: dict[str, list[str]] = {}
    for method_id, method in nodes.items():
        if method.get(":LABEL") != "METHOD":
            continue
        filename = method.get("FILENAME")
        if not filename:
            continue
        source_file = Path(filename)
        if not source_file.is_absolute():
            source_file = repo_path / source_file
        try:
            relative_file = source_file.resolve().relative_to(repo_path.resolve()).as_posix()
        except (OSError, ValueError):
            continue
        if relative_file not in source_text_cache:
            try:
                source_text_cache[relative_file] = (repo_path / relative_file).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                source_text_cache[relative_file] = []
        lines = source_text_cache[relative_file]
        try:
            method_line = int(method.get("LINE_NUMBER", "0"))
        except ValueError:
            method_line = 0
        if not lines or method_line < 1:
            continue
        signature = lines[method_line - 1] if method_line <= len(lines) else ""
        decorators = lines[max(0, method_line - 20):method_line - 1]
        route_decorator = ""
        for decorator_index in range(len(decorators) - 1, -1, -1):
            if _PYTHON_ROUTE_DECORATOR.search(decorators[decorator_index]):
                route_decorator = "\n".join(decorators[decorator_index:])
                break
        route_names = {
            match.group("flask") or match.group("fastapi")
            for match in _PYTHON_ROUTE_PARAMETER.finditer(route_decorator)
        }
        params = parameters_for_method.get(method_id, [])
        source_parameter_names: set[str] = set()
        source_parameter_ids: list[str] = []
        if route_decorator:
            # Path placeholders are exact. FastAPI also binds ordinary
            # parameters from query/body input, matching the shared model.
            fastapi = "{" in route_decorator
            for index, parameter_id in params:
                name = nodes.get(parameter_id, {}).get("NAME", "")
                if name in route_names or (fastapi and name not in {"self", "cls", "request", "req"}):
                    source_parameter_ids.append(parameter_id)
                    source_parameter_names.add(name)
        elif re.search(r"\bdef\s+\w+\s*\(\s*(?:request|req)\s*,", signature):
            # Django passes path converters as named view parameters or in
            # **kwargs. A view-shaped signature is the framework source cue.
            for index, parameter_id in params:
                name = nodes.get(parameter_id, {}).get("NAME", "")
                if index > 1 or name.startswith("kwargs"):
                    source_parameter_ids.append(parameter_id)
                    source_parameter_names.add(name)
        if source_parameter_names:
            changed_parameter = re.compile(
                r"^\s*(?:" + "|".join(re.escape(name) for name in sorted(source_parameter_names))
                + r")\s*(?:[+\-*/%]?=|\+=|-=|\*=|/=)"
            )
            method_end = int(method.get("LINE_NUMBER_END", method_line) or method_line)
            method_body = lines[max(0, method_line - 1):method_end]
            if not any(changed_parameter.search(line) for line in method_body):
                pending = [method_id]
                descendants: set[str] = set()
                while pending:
                    current = pending.pop()
                    for child_id in ast_children.get(current, ()):
                        if child_id not in descendants:
                            descendants.add(child_id)
                            pending.append(child_id)
                for identifier_id in descendants:
                    identifier = nodes.get(identifier_id, {})
                    if identifier.get(":LABEL") == "IDENTIFIER" and identifier.get("NAME") in source_parameter_names:
                        sources.append(identifier_id)
                if not any(
                    nodes.get(identifier_id, {}).get(":LABEL") == "IDENTIFIER"
                    and nodes.get(identifier_id, {}).get("NAME") in source_parameter_names
                    for identifier_id in descendants
                ):
                    sources.extend(source_parameter_ids)
                # Joern models **kwargs as a mapping parameter and does not
                # emit a stable identifier definition for subscripting it.
                sources.extend(
                    parameter_id for parameter_id in source_parameter_ids
                    if nodes.get(parameter_id, {}).get("NAME", "").startswith("kwargs")
                )
    sources = sorted(set(sources))
    sinks: list[tuple[str, str]] = []
    for call_id, call in nodes.items():
        if call.get(":LABEL") != "CALL" or call.get("NAME", "").casefold() not in _PYTHON_SQL_SINK_NAMES:
            continue
        for argument_id in set(arguments.get(call_id, ())):
            if nodes.get(argument_id, {}).get("ARGUMENT_INDEX") == "1":
                sinks.append((call_id, argument_id))

    path_file: dict[str, str] = {}
    for data_path in export_dir.rglob("nodes_METHOD_data.csv"):
        header_path = data_path.with_name("nodes_METHOD_header.csv")
        for method in _rows(data_path, header_path) or ():
            normalized = {_property_name(key): value for key, value in method.items()}
            method_id, filename = normalized.get(":ID"), normalized.get("FILENAME")
            if method_id and filename:
                path_file[method_id] = filename
    method_file_for_node: dict[str, str] = {}
    for method_id, filename in path_file.items():
        pending = [method_id]
        seen: set[str] = set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            method_file_for_node.setdefault(current, filename)
            pending.extend(ast_children.get(current, ()))

    def location(node_id: str) -> dict | None:
        node = nodes.get(node_id, {})
        filename = node.get("FILENAME") or method_file_for_node.get(node_id)
        if not filename:
            return None
        source_path = Path(filename)
        if not source_path.is_absolute():
            source_path = repo_path / source_path
        try:
            relative = source_path.resolve().relative_to(repo_path.resolve()).as_posix()
        except (OSError, ValueError):
            return None
        item = {"file": relative, "message": str(node.get("CODE", ""))[:1000]}
        try:
            line = int(node.get("LINE_NUMBER", "0"))
        except ValueError:
            line = 0
        if line > 0:
            item["line"] = line
        return item

    output: list[dict] = []
    for sink_call, sink_argument in sinks:
        queue = deque([sink_argument])
        next_node: dict[str, str | None] = {sink_argument: None}
        found_sources: list[str] = []
        source_set = set(sources)
        while queue and len(next_node) <= _MAX_CPG_NODES:
            current = queue.popleft()
            if current in source_set:
                found_sources.append(current)
            for predecessor in reverse_adjacency.get(current, ()):
                if predecessor not in next_node:
                    next_node[predecessor] = current
                    queue.append(predecessor)
        seen_source_locations: set[tuple[str, int | None]] = set()
        for found_source in found_sources:
            node_ids = [found_source]
            while node_ids[-1] != sink_argument:
                next_id = next_node.get(node_ids[-1])
                if next_id is None:
                    break
                node_ids.append(next_id)
            locations = [location(node_id) for node_id in node_ids]
            if len(locations) < 2 or any(item is None for item in locations):
                continue
            locations = [item for item in locations if item is not None]
            if not any(item["file"] != locations[0]["file"] for item in locations[1:]):
                continue
            identity = (locations[0]["file"], locations[0].get("line"))
            if identity in seen_source_locations:
                continue
            seen_source_locations.add(identity)
            output.append({
                "tool": "joern",
                "rule_id": "python-cross-file-sql-injection",
                "rule_name": "Request input reaches SQL text across files",
                "level": "warning",
                "message": "Request input reaches the SQL text argument through a resolved cross-file call path.",
                "source": locations[0],
                "hops": locations[1:-1],
                "sink": locations[-1],
                "confidence": "matched",
                "evidence_type": "static",
            })
            if len(output) >= _MAX_FLOW_PATHS:
                break
        if len(output) >= _MAX_FLOW_PATHS:
            break
    return output
