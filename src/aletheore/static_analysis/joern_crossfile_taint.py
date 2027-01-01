"""Conservative cross-file taint extraction from Joern's exported CPG CSV.

This first model is intentionally narrow: Python request query/form values and
Flask/FastAPI/Django handler parameters to the SQL text argument of execute-
style calls. Results remain hints until the model has held-out precision
evidence.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict, deque
from itertools import chain
from pathlib import Path

_MAX_CPG_NODES = 1_000_000
_MAX_CPG_EDGES = 4_000_000
_MAX_FLOW_PATHS = 500
_PYTHON_REQUEST_SOURCE = re.compile(
    r"\b(?:request|req)\.(?:args|form|values|GET|POST|query_params|path_params)\b"
    r"|\b(?:request|req)\.get_json\s*\("
)
_PYTHON_SQL_SINK_NAMES = {"execute", "executemany", "raw"}
_PYTHON_ROUTE_DECORATOR = re.compile(r"@\s*[\w.]+\.(?:route|get|post|put|patch|delete|api_route)\s*\(")
_PYTHON_ROUTE_PARAMETER = re.compile(r"(?:<(?:(?:\w+):)?(?P<flask>\w+)>|\{(?P<fastapi>\w+)\})")


class CPGExportLimitExceeded(RuntimeError):
    """Joern CSV output exceeds the bounded in-memory graph model."""


def _rows(data_path: Path, header_path: Path):
    """Read Joern's Neo4j CSV pair without assuming property order."""
    if not data_path.exists() or not header_path.exists():
        return
    with header_path.open(encoding="utf-8", newline="") as header, data_path.open(encoding="utf-8", newline="") as data:
        yield from csv.DictReader(chain(header, data))


def _property_name(name: str) -> str:
    return re.sub(r":(?:string|int|boolean)$", "", name)


def _export_files(export_dir: Path, pattern: str) -> list[Path]:
    """Export files in a fixed order; directory order differs between filesystems."""
    return sorted(export_dir.rglob(pattern))


def _merge_node(nodes: dict[str, dict], node_id: str, values: dict) -> None:
    """Combine rows for one node id so the result does not depend on which file is read first."""
    node = nodes.setdefault(node_id, {})
    for key, value in values.items():
        if value or key not in node:
            node[key] = value


def extract_python_request_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Return request-to-SQL, command, HTTP-client, and file-path CPG paths.

    Intraprocedural REACHING_DEF edges are combined with argument-to-formal
    parameter edges only for a uniquely resolved internal method and matching
    parameter index. Ambiguous calls are left unlinked.
    """
    nodes: dict[str, dict] = {}
    edge_rows: dict[str, list[tuple[str, str]]] = defaultdict(list)
    arguments: dict[str, list[str]] = defaultdict(list)
    edge_count = 0

    for data_path in _export_files(export_dir, "nodes_*_data.csv"):
        header_path = data_path.with_name(data_path.name.replace("_data.csv", "_header.csv"))
        for raw in _rows(data_path, header_path) or ():
            node_id = raw.get(":ID")
            if not node_id:
                continue
            if len(nodes) >= _MAX_CPG_NODES and node_id not in nodes:
                raise CPGExportLimitExceeded(f"Joern CPG node count exceeded {_MAX_CPG_NODES}")
            node = {_property_name(key): value for key, value in raw.items()}
            _merge_node(nodes, node_id, node)

    if not nodes:
        return []

    for edge_type in ("REACHING_DEF", "AST"):
        for data_path in _export_files(export_dir, f"edges_{edge_type}_data.csv"):
            header_path = data_path.with_name(f"edges_{edge_type}_header.csv")
            for row in _rows(data_path, header_path) or ():
                start, end = row.get(":START_ID"), row.get(":END_ID")
                if start and end:
                    edge_rows[edge_type].append((start, end))
                    edge_count += 1
                    if edge_count > _MAX_CPG_EDGES:
                        raise CPGExportLimitExceeded(f"Joern CPG edge count exceeded {_MAX_CPG_EDGES}")
    for data_path in _export_files(export_dir, "edges_ARGUMENT_data.csv"):
        header_path = data_path.with_name("edges_ARGUMENT_header.csv")
        for row in _rows(data_path, header_path) or ():
            start, end = row.get(":START_ID"), row.get(":END_ID")
            if start and end:
                arguments[start].append(end)
                edge_count += 1
                if edge_count > _MAX_CPG_EDGES:
                    raise CPGExportLimitExceeded(f"Joern CPG edge count exceeded {_MAX_CPG_EDGES}")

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
    sinks: list[tuple[str, str, str, str, str, str]] = []
    for call_id, call in nodes.items():
        if call.get(":LABEL") != "CALL":
            continue
        name = call.get("NAME", "").casefold()
        full_name = call.get("METHOD_FULL_NAME", "").casefold()
        if name in _PYTHON_SQL_SINK_NAMES:
            sink_type, rule_id, rule_name, cwe = (
                "sql", "python-cross-file-sql-injection",
                "Request input reaches SQL text across files", "CWE-89",
            )
        elif name in {"system", "popen"} and full_name.startswith("os."):
            sink_type, rule_id, rule_name, cwe = (
                "command", "python-cross-file-command-injection",
                "Request input reaches an OS command across files", "CWE-78",
            )
        elif name in {"get", "post", "put", "patch", "delete", "request", "urlopen"} and (
            full_name.startswith(("requests.", "httpx.", "aiohttp."))
            or full_name in {"urllib.request.urlopen", "urllib.urlopen"}
        ):
            sink_type, rule_id, rule_name, cwe = (
                "ssrf", "python-cross-file-ssrf",
                "Request input reaches an HTTP client URL across files", "CWE-918",
            )
        elif name in {"open", "os.open"} and full_name in {"open", "builtins.open", "io.open", "os.open"}:
            sink_type, rule_id, rule_name, cwe = (
                "path", "python-cross-file-path-traversal",
                "Request input reaches a filesystem path across files", "CWE-22",
            )
        else:
            continue
        for argument_id in set(arguments.get(call_id, ())):
            argument_index = nodes.get(argument_id, {}).get("ARGUMENT_INDEX")
            allowed_indexes = {"1"}
            if name == "request" and sink_type == "ssrf":
                allowed_indexes = {"2"}
            if argument_index in allowed_indexes:
                sinks.append((call_id, argument_id, sink_type, rule_id, rule_name, cwe))

    path_file: dict[str, str] = {}
    for data_path in _export_files(export_dir, "nodes_METHOD_data.csv"):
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
        try:
            column = int(node.get("COLUMN_NUMBER", "0"))
        except ValueError:
            column = 0
        if column > 0:
            item["column"] = column
        return item

    output: list[dict] = []
    for sink_call, sink_argument, sink_type, rule_id, rule_name, cwe in sinks:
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
            sink_location = location(sink_call)
            if sink_location is None:
                continue
            if not any(item["file"] != locations[0]["file"] for item in locations[1:]):
                continue
            identity = (locations[0]["file"], locations[0].get("line"))
            if identity in seen_source_locations:
                continue
            seen_source_locations.add(identity)
            output.append({
                "tool": "joern",
                "rule_id": rule_id,
                "rule_name": rule_name,
                "level": "warning",
                "message": (
                    "Request input reaches an OS command through a resolved cross-file call path."
                    if sink_type == "command"
                    else "Request input reaches an HTTP client URL through a resolved cross-file call path."
                    if sink_type == "ssrf"
                    else "Request input reaches a filesystem path through a resolved cross-file call path."
                    if sink_type == "path"
                    else "Request input reaches the SQL text argument through a resolved cross-file call path."
                ),
                "source": locations[0],
                "hops": locations[1:-1],
                "sink": sink_location,
                "confidence": "matched",
                "evidence_type": "static",
                "cwe": cwe,
            })
            if len(output) >= _MAX_FLOW_PATHS:
                break
        if len(output) >= _MAX_FLOW_PATHS:
            break
    return output


# Preserve the original internal entry point for integrations that imported
# the SQL-named function before the CPG adapter gained additional sink classes.
extract_python_request_sql_flows = extract_python_request_flows


def extract_java_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract narrow Java servlet-to-SQL flows crossing a resolved method call."""
    nodes: dict[str, dict] = {}
    edges: dict[str, list[tuple[str, str]]] = defaultdict(list)
    arguments: dict[str, list[str]] = defaultdict(list)
    edge_count = 0
    for data_path in _export_files(export_dir, "nodes_*_data.csv"):
        header = data_path.with_name(data_path.name.replace("_data.csv", "_header.csv"))
        for row in _rows(data_path, header) or ():
            node_id = row.get(":ID")
            if node_id and len(nodes) >= _MAX_CPG_NODES and node_id not in nodes:
                raise CPGExportLimitExceeded(f"Joern CPG node count exceeded {_MAX_CPG_NODES}")
            if node_id:
                _merge_node(nodes, node_id, {_property_name(key): value for key, value in row.items()})
    for kind in ("AST", "REACHING_DEF", "ARGUMENT"):
        for data_path in _export_files(export_dir, f"edges_{kind}_data.csv"):
            header = data_path.with_name(f"edges_{kind}_header.csv")
            for row in _rows(data_path, header) or ():
                start, end = row.get(":START_ID"), row.get(":END_ID")
                if not start or not end:
                    continue
                edges[kind].append((start, end))
                edge_count += 1
                if edge_count > _MAX_CPG_EDGES:
                    raise CPGExportLimitExceeded(f"Joern CPG edge count exceeded {_MAX_CPG_EDGES}")
                if kind == "ARGUMENT":
                    arguments[start].append(end)
    methods: dict[str, set[str]] = defaultdict(set)
    formals: dict[str, list[tuple[int, str]]] = defaultdict(list)
    ast_children: dict[str, list[str]] = defaultdict(list)
    for parent, child in edges["AST"]:
        ast_children[parent].append(child)
        method, parameter = nodes.get(parent, {}), nodes.get(child, {})
        if method.get(":LABEL") == "METHOD" and parameter.get(":LABEL") == "METHOD_PARAMETER_IN":
            try:
                formals[method.get("FULL_NAME", "")].append((int(parameter.get("INDEX", "0")), child))
            except ValueError:
                pass
    for node_id, node in nodes.items():
        if node.get(":LABEL") == "METHOD" and node.get("FULL_NAME"):
            methods[node["FULL_NAME"]].add(node_id)
    flow_edges = list(edges["REACHING_DEF"])
    for call_id, call in nodes.items():
        if call.get(":LABEL") != "CALL":
            continue
        full_name = call.get("METHOD_FULL_NAME", "")
        if len(methods.get(full_name, ())) != 1:
            continue
        for argument_id in set(arguments.get(call_id, ())):
            try:
                index = int(nodes.get(argument_id, {}).get("ARGUMENT_INDEX", "0"))
            except ValueError:
                continue
            matches = [param for param_index, param in formals.get(full_name, ()) if param_index == index]
            if len(matches) == 1:
                flow_edges.append((argument_id, matches[0]))
    reverse: dict[str, list[str]] = defaultdict(list)
    for start, end in flow_edges:
        reverse[end].append(start)

    sources = {
        node_id for node_id, node in nodes.items()
        if node.get(":LABEL") == "CALL"
        and node.get("NAME", "") in {
            "getParameter", "getParameterValues", "getParameterMap", "getParameterNames",
            "getHeader", "getHeaders", "getQueryString", "getRequestURI", "getPathInfo", "getServletPath",
        }
        and (
            "HttpServletRequest." in node.get("METHOD_FULL_NAME", "")
            or "HttpServletRequestWrapper." in node.get("METHOD_FULL_NAME", "")
        )
    }
    sink_names = {"execute", "executeQuery", "executeUpdate", "addBatch", "prepareStatement", "prepareCall"}
    sinks: list[tuple[str, str, str, str, str, str]] = []
    for call_id, call in nodes.items():
        full_name = call.get("METHOD_FULL_NAME", "")
        call_name = call.get("NAME", "")
        is_sql_api = (
            full_name.startswith(("java.sql.Statement.", "java.sql.Connection."))
            or ".JdbcTemplate." in full_name
            or ".EntityManager." in full_name
            or ".Session." in full_name
        )
        is_process_api = (
            full_name.startswith(("java.lang.Runtime.exec", "java.lang.ProcessBuilder.<init>", "java.lang.ProcessBuilder.command"))
            and call_name in {"exec", "<init>", "command"}
        )
        is_http_url_api = (
            (full_name.startswith("java.net.URL.<init>") and call_name == "<init>")
            or (
                full_name.startswith("org.springframework.web.client.RestTemplate.")
                and call_name in {"getForObject", "getForEntity", "postForObject", "postForEntity", "put", "delete", "exchange"}
            )
        )
        is_file_path_api = (
            (
                full_name.startswith((
                    "java.nio.file.Files.readString", "java.nio.file.Files.readAllBytes",
                    "java.nio.file.Files.newInputStream", "java.nio.file.Files.newBufferedReader",
                    "java.nio.file.Paths.get", "java.nio.file.Path.of",
                    "java.io.FileInputStream.<init>", "java.io.FileReader.<init>",
                ))
                and call_name in {"readString", "readAllBytes", "newInputStream", "newBufferedReader", "get", "of", "<init>"}
            )
        )
        if call.get(":LABEL") != "CALL":
            continue
        if call_name in sink_names and is_sql_api:
            sink_kind, rule_id, rule_name, cwe = "sql", "java-cross-file-sql-injection", "Servlet request input reaches SQL text across files", "CWE-89"
        elif is_process_api:
            sink_kind, rule_id, rule_name, cwe = "command", "java-cross-file-command-injection", "Servlet request input reaches process execution across files", "CWE-78"
        elif is_http_url_api:
            sink_kind, rule_id, rule_name, cwe = "ssrf", "java-cross-file-ssrf", "Servlet request input reaches an HTTP client URL across files", "CWE-918"
        elif is_file_path_api:
            sink_kind, rule_id, rule_name, cwe = "path", "java-cross-file-path-traversal", "Servlet request input reaches a filesystem path across files", "CWE-22"
        else:
            continue
        for argument_id in set(arguments.get(call_id, ())):
            if nodes.get(argument_id, {}).get("ARGUMENT_INDEX") == "1":
                sinks.append((call_id, argument_id, sink_kind, rule_id, rule_name, cwe))

    file_by_method: dict[str, str] = {}
    for data_path in _export_files(export_dir, "nodes_METHOD_data.csv"):
        header = data_path.with_name("nodes_METHOD_header.csv")
        for row in _rows(data_path, header) or ():
            method_id = row.get(":ID")
            filename = next((value for key, value in row.items() if _property_name(key) == "FILENAME"), "")
            if method_id and filename:
                file_by_method[method_id] = filename
    file_by_node: dict[str, str] = {}
    for method_id, filename in file_by_method.items():
        pending, seen = [method_id], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            file_by_node.setdefault(current, filename)
            pending.extend(ast_children.get(current, ()))

    def location(node_id: str) -> dict | None:
        node = nodes.get(node_id, {})
        filename = node.get("FILENAME") or file_by_node.get(node_id)
        if not filename:
            return None
        path = Path(filename)
        if not path.is_absolute():
            path = repo_path / path
        try:
            relative = path.resolve().relative_to(repo_path.resolve()).as_posix()
        except (OSError, ValueError):
            return None
        try:
            line = int(node.get("LINE_NUMBER", "0"))
        except ValueError:
            line = 0
        result = {"file": relative, "message": str(node.get("CODE", ""))[:1000]}
        if line > 0:
            result["line"] = line
        try:
            column = int(node.get("COLUMN_NUMBER", "0"))
        except ValueError:
            column = 0
        if column > 0:
            result["column"] = column
        return result

    output: list[dict] = []
    for sink_call, sink_argument, sink_kind, rule_id, rule_name, cwe in sinks:
        queue = deque([sink_argument])
        next_node: dict[str, str | None] = {sink_argument: None}
        found: list[str] = []
        while queue and len(next_node) <= _MAX_CPG_NODES:
            current = queue.popleft()
            if current in sources:
                found.append(current)
            for predecessor in reverse.get(current, ()):
                if predecessor not in next_node:
                    next_node[predecessor] = current
                    queue.append(predecessor)
        seen: set[tuple[str, int | None]] = set()
        for source_id in found:
            chain = [source_id]
            while chain[-1] != sink_argument and next_node.get(chain[-1]) is not None:
                chain.append(next_node[chain[-1]])
            locations = [location(node_id) for node_id in chain]
            if len(locations) < 2 or any(item is None for item in locations):
                continue
            locations = [item for item in locations if item is not None]
            sink_location = location(sink_call)
            if sink_location is None:
                continue
            if not any(item["file"] != locations[0]["file"] for item in locations[1:]):
                continue
            identity = (locations[0]["file"], locations[0].get("line"))
            if identity in seen:
                continue
            seen.add(identity)
            output.append({
                "tool": "joern", "rule_id": rule_id,
                "rule_name": rule_name,
                "level": "warning",
                "message": (
                    "Servlet request input reaches process execution through a resolved cross-file call path."
                    if sink_kind == "command"
                    else "Servlet request input reaches an HTTP client URL through a resolved cross-file call path."
                    if sink_kind == "ssrf"
                    else "Servlet request input reaches a filesystem path through a resolved cross-file call path."
                    if sink_kind == "path"
                    else "Servlet request input reaches SQL text through a resolved cross-file call path."
                ),
                "source": locations[0], "hops": locations[1:-1], "sink": sink_location,
                "confidence": "matched", "evidence_type": "static",
                "cwe": cwe,
            })
            if len(output) >= _MAX_FLOW_PATHS:
                break
        if len(output) >= _MAX_FLOW_PATHS:
            break
    return output


def extract_javascript_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract JS/TS request paths to SQL, shell, HTTP, and filesystem sinks."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"^\s*(?:(?:req|request)\s*\.\s*(?:query|params|body|headers|cookies)"
            r"|ctx\s*\.\s*(?:query|params|cookies)"
            r"|ctx\s*\.\s*request\s*\.\s*(?:query|params|body|headers|cookies))\b"
        ),
        sink_names={
            "query", "execute", "raw", "all", "run", "exec", "prepare", "execsync",
            "get", "post", "put", "patch", "delete", "request", "fetch", "axios",
            "readfile", "readfilesync", "writefile", "writefilesync", "createreadstream", "createwritestream", "open", "opensync",
        },
        rule_id="javascript-cross-file-sql-injection",
        rule_name="Request input may reach dynamic SQL across files",
        sink_kinds={
            "query": ("sql", "javascript-cross-file-sql-injection", "Request input may reach dynamic SQL across files", "CWE-89"),
            "execute": ("sql", "javascript-cross-file-sql-injection", "Request input may reach dynamic SQL across files", "CWE-89"),
            "raw": ("sql", "javascript-cross-file-sql-injection", "Request input may reach dynamic SQL across files", "CWE-89"),
            "all": ("sql", "javascript-cross-file-sql-injection", "Request input may reach dynamic SQL across files", "CWE-89"),
            "run": ("sql", "javascript-cross-file-sql-injection", "Request input may reach dynamic SQL across files", "CWE-89"),
            "prepare": ("sql", "javascript-cross-file-sql-injection", "Request input may reach dynamic SQL across files", "CWE-89"),
            "exec": ("command", "javascript-cross-file-command-injection", "Request input may reach a shell command across files", "CWE-78"),
            "execsync": ("command", "javascript-cross-file-command-injection", "Request input may reach a shell command across files", "CWE-78"),
            **{
                name: ("ssrf", "javascript-cross-file-ssrf", "Request input may reach an HTTP client URL across files", "CWE-918")
                for name in ("get", "post", "put", "patch", "delete", "request", "fetch", "axios")
            },
            **{
                name: ("path", "javascript-cross-file-path-traversal", "Request input may reach a filesystem path across files", "CWE-22")
                for name in ("readfile", "readfilesync", "writefile", "writefilesync", "createreadstream", "createwritestream", "open", "opensync")
            },
        },
        sink_full_name_patterns={
            name: re.compile(pattern, re.IGNORECASE)
            for name, pattern in {
                "get": r"^(?:axios|axios\.default|axios\.AxiosInstance|(?:node:)?https?|node-fetch|fetch)(?:\.|$|:)",
                "post": r"^(?:axios|axios\.default|axios\.AxiosInstance|(?:node:)?https?|node-fetch)(?:\.|$|:)",
                "put": r"^(?:axios|axios\.default|axios\.AxiosInstance|(?:node:)?https?)(?:\.|$|:)",
                "patch": r"^(?:axios|axios\.default|axios\.AxiosInstance)(?:\.|$|:)",
                "delete": r"^(?:axios|axios\.default|axios\.AxiosInstance|(?:node:)?https?)(?:\.|$|:)",
                "request": r"^(?:axios|axios\.default|axios\.AxiosInstance|(?:node:)?https?)(?:\.|$|:)",
                "fetch": r"^(?:fetch|global\.fetch|window\.fetch|node-fetch|node_fetch)(?:$|:)",
                "axios": r"^(?:axios|axios\.default)(?:$|:)",
                "readfile": r"^(?:fs|node:fs|fs\.promises|node:fs\.promises|node:fs/promises)\.readFile(?:$|:)",
                "readfilesync": r"^(?:fs|node:fs)\.readFileSync(?:$|:)",
                "writefile": r"^(?:fs|node:fs|fs\.promises|node:fs\.promises|node:fs/promises)\.writeFile(?:$|:)",
                "writefilesync": r"^(?:fs|node:fs)\.writeFileSync(?:$|:)",
                "createreadstream": r"^(?:fs|node:fs)\.createReadStream(?:$|:)",
                "createwritestream": r"^(?:fs|node:fs)\.createWriteStream(?:$|:)",
                "open": r"^(?:fs|node:fs|fs\.promises|node:fs\.promises|node:fs/promises)\.open(?:$|:)",
                "opensync": r"^(?:fs|node:fs)\.openSync(?:$|:)",
            }.items()
        },
    )


def extract_ruby_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract Rails/Sinatra request-to-SQL and shell paths across local calls."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"^\s*(?:params\s*(?:\[|\.\s*(?:fetch|permit)\b)"
            r"|request\s*\.\s*params\s*\[)"
        ),
        sink_names={
            "find_by_sql", "exec_query", "execute", "select_all", "query", "raw",
            "system", "exec", "spawn", "popen", "get", "get_response", "open",
        },
        rule_id="ruby-cross-file-sql-injection",
        rule_name="Request input may reach dynamic SQL across files",
        sink_argument_indexes={name: {"1"} for name in ("system", "exec", "spawn", "popen")},
        sink_kinds={
            name: (
                "command",
                "ruby-cross-file-command-injection",
                "Ruby request input may reach shell execution across files",
                "CWE-78",
            )
            for name in ("system", "exec", "spawn", "popen")
        } | {
            name: (
                "ssrf",
                "ruby-cross-file-ssrf",
                "Ruby request input may reach an HTTP client URL across files",
                "CWE-918",
            )
            for name in ("get", "get_response", "open")
        },
        sink_full_name_patterns={
            "get": re.compile(r"^Net::HTTP\.(?:get|get_response)(?:$|:)", re.IGNORECASE),
            "get_response": re.compile(r"^Net::HTTP\.get_response(?:$|:)", re.IGNORECASE),
            "open": re.compile(r"^(?:URI|OpenURI)\.open(?:$|:)", re.IGNORECASE),
        },
        bound_argument=re.compile(
            r"^\s*\[\s*(?:\"[^\"]*\?[^\"]*\"|'[^']*\?[^']*')\s*,",
            re.DOTALL,
        ),
    )


def extract_kotlin_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract Ktor request-property flows into SQL and process sinks."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"^\s*(?:call\s*\.\s*request\s*\.\s*(?:queryParameters|headers|cookies)"
            r"|call\s*\.\s*(?:parameters|request\.receive))\b"
        ),
        sink_names={"query", "execute", "executeQuery", "executeUpdate", "raw", "prepareStatement", "update", "exec", "command", "<init>", "get", "post", "put", "delete", "request"},
        rule_id="kotlin-cross-file-sql-injection",
        rule_name="Ktor request input may reach dynamic SQL across files",
        sink_argument_indexes={"exec": {"1"}, "command": {"1"}, "<init>": {"1"}},
        sink_kinds={
            name: (
                "command",
                "kotlin-cross-file-command-injection",
                "Ktor request input may reach JVM process execution across files",
                "CWE-78",
            )
            for name in ("exec", "command", "<init>")
        } | {
            name: (
                "ssrf",
                "kotlin-cross-file-ssrf",
                "Ktor request input may reach an HTTP client URL across files",
                "CWE-918",
            )
            for name in ("get", "post", "put", "delete", "request")
        },
        sink_full_name_patterns={
            name: re.compile(
                r"^io\.ktor\.client\.(?:HttpClient\.|request(?:\.(?:HttpRequestBuilder|HttpRequestPipeline))?\.)" + name + r"(?:$|:)",
                re.IGNORECASE,
            )
            for name in ("get", "post", "put", "delete", "request")
        },
    )


def extract_php_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract PHP request input into SQL and process sinks across local calls."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"^\s*(?:\$_(?:GET|POST|REQUEST|COOKIE)\s*\["
            r"|\$?(?:request|req)\s*->\s*(?:input|query|post|all)\b"
            r"|request\s*\()",
            re.IGNORECASE,
        ),
        sink_names={
            "query", "exec", "execute", "prepare", "raw", "mysqli_query", "pg_query",
            "system", "shell_exec", "passthru", "popen", "proc_open",
            "curl_init", "get", "post", "request",
        },
        rule_id="php-cross-file-sql-injection",
        rule_name="Request input may reach dynamic SQL across files",
        sql_argument_indexes={"1", "2"},
        sink_kinds={
            name: (
                "command",
                "php-cross-file-command-injection",
                "PHP request input may reach shell execution across files",
                "CWE-78",
            )
            for name in ("exec", "system", "shell_exec", "passthru", "popen", "proc_open")
        } | {
            name: (
                "ssrf",
                "php-cross-file-ssrf",
                "PHP request input may reach an HTTP client URL across files",
                "CWE-918",
            )
            for name in ("curl_init", "get", "post", "request")
        },
        sink_argument_indexes={
            "exec": {"1"}, "system": {"1"}, "shell_exec": {"1"}, "passthru": {"1"},
            "popen": {"1"}, "proc_open": {"1"}, "curl_init": {"1"},
            "get": {"1"}, "post": {"1"}, "request": {"2"},
        },
        sink_full_name_patterns={
            "curl_init": re.compile(r"^(?:php::)?curl_init(?:$|:)", re.IGNORECASE),
            "get": re.compile(r"^GuzzleHttp\\Client(?:\.|::)get(?:$|:)", re.IGNORECASE),
            "post": re.compile(r"^GuzzleHttp\\Client(?:\.|::)post(?:$|:)", re.IGNORECASE),
            "request": re.compile(r"^GuzzleHttp\\Client(?:\.|::)request(?:$|:)", re.IGNORECASE),
        },
    )


def extract_c_cpp_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract selected C/C++ external input paths into SQL, shell, and URL sinks."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"^\s*(?:MHD_lookup_connection_value|mg_http_get_var)\s*\(|"
            r"(?:req|request)\s*\.\s*(?:url_params|body|headers)\b|"
            r"^\s*(?:recv|read|fgets|fread)\s*\(",
            re.IGNORECASE,
        ),
        sink_names={
            "sqlite3_exec", "sqlite3_prepare", "sqlite3_prepare_v2", "mysql_query",
            "pqexec", "pqexecparams", "query", "execute", "raw", "system", "popen", "curl_easy_setopt",
        },
        rule_id="c-cpp-cross-file-sql-injection",
        rule_name="HTTP request input may reach raw SQL across files",
        sql_argument_indexes={"1", "2"},
        sink_argument_indexes={"system": {"1"}, "popen": {"1"}, "curl_easy_setopt": {"3"}},
        source_argument_indexes={"recv": {"2"}, "read": {"2"}, "fgets": {"1"}, "fread": {"1"}},
        sink_kinds={
            name: (
                "command",
                "c-cpp-cross-file-command-injection",
                "C/C++ external input may reach shell execution across files",
                "CWE-78",
            )
            for name in ("system", "popen")
        } | {
            "curl_easy_setopt": (
                "ssrf",
                "c-cpp-cross-file-ssrf",
                "C/C++ request input may reach a libcurl URL across files",
                "CWE-918",
            ),
        },
        sink_call_code_patterns={"curl_easy_setopt": re.compile(r"\bCURLOPT_URL\b")},
        sink_full_name_patterns={
            "curl_easy_setopt": re.compile(r"^(?:curl_easy_setopt|.*::curl_easy_setopt)(?:$|:)", re.IGNORECASE),
        },
        require_sql_keyword=False,
    )


def extract_csharp_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract ASP.NET request values into SQL and process sinks across helpers."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"^\s*(?:Request|HttpContext\s*\.\s*Request)\s*\.\s*(?:Query|Form|Headers|Cookies)\b",
            re.IGNORECASE,
        ),
        sink_names={
            "executesqlraw", "executesqlinterpolated", "fromsqlraw", "fromsqlinterpolated",
            "sqlqueryraw", "execute", "executereader", "executenonquery", "query", "raw", "start",
            "getasync", "getstringasync", "getbytearrayasync", "getstreamasync",
        },
        rule_id="csharp-cross-file-sql-injection",
        rule_name="ASP.NET request input may reach dynamic SQL across files",
        sink_argument_indexes={"start": {"2"}},
        sink_kinds={
            "start": (
                "command",
                "csharp-cross-file-command-injection",
                "ASP.NET request input may reach process arguments across files",
                "CWE-78",
            ),
            **{
                name: (
                    "ssrf",
                    "csharp-cross-file-ssrf",
                    "ASP.NET request input may reach an HttpClient URL across files",
                    "CWE-918",
                )
                for name in ("getasync", "getstringasync", "getbytearrayasync", "getstreamasync")
            },
        },
        sink_full_name_patterns={
            name: re.compile(r"^System\.Net\.Http\.HttpClient\." + name + r"(?:$|:)", re.IGNORECASE)
            for name in ("getasync", "getstringasync", "getbytearrayasync", "getstreamasync")
        },
    )


def extract_rust_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract Rust web request values into SQL, process, and HTTP URL sinks."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"\b(?:Query|Path|Json|Form|web::Query|web::Path|web::Json|web::Form)\s*(?:<[^>]+>)?\s*\("
            r"|\b(?:query|query_as|query_scalar|sql_query)\s*\(\s*format!\s*\(",
        ),
        sink_names={"query", "query_as", "query_scalar", "sql_query", "execute", "load", "get_result", "first", "batch_execute", "new", "get", "post", "put", "delete", "request"},
        rule_id="rust-cross-file-sql-injection",
        rule_name="Rust web request input may reach dynamic SQL across files",
        sink_kinds={
            "new": (
                "command",
                "rust-cross-file-command-injection",
                "Rust web request input may select a process executable across files",
                "CWE-78",
            ),
        } | {
            name: (
                "ssrf",
                "rust-cross-file-ssrf",
                "Rust web request input may reach a reqwest URL across files",
                "CWE-918",
            )
            for name in ("get", "post", "put", "delete", "request")
        },
        sink_argument_indexes={"new": {"1"}, "request": {"2"}},
        sink_full_name_patterns={
            name: re.compile(
                r"^reqwest::(?:(?:blocking::)?Client\.|(?:blocking::)?)" + name + r"(?:$|:)",
                re.IGNORECASE,
            )
            for name in ("get", "post", "put", "delete", "request")
        },
        require_sql_keyword=False,
    )


def extract_swift_request_sql_flows(export_dir: Path, repo_path: Path) -> list[dict]:
    """Extract Vapor request values into SQL, POSIX shell, and URLSession sinks."""
    return _extract_request_sql_flows(
        export_dir,
        repo_path,
        request_source=re.compile(
            r"\b(?:req|request)\s*\.\s*(?:query|parameters|content)\b"
            r"|\b(?:query|parameters)\s*\.\s*(?:get|all)\s*\("
            r"|\breq\s*\.\s*content\s*\.\s*decode\s*\(",
            re.IGNORECASE,
        ),
        sink_names={"raw", "query", "all", "run", "execute", "sql", "system", "popen", "data"},
        rule_id="swift-cross-file-sql-injection",
        rule_name="Swift Vapor request input may reach raw SQL across files",
        sink_kinds={
            name: (
                "command",
                "swift-cross-file-command-injection",
                "Swift Vapor request input may reach POSIX shell execution across files",
                "CWE-78",
            )
            for name in ("system", "popen")
        } | {
            "data": (
                "ssrf",
                "swift-cross-file-ssrf",
                "Vapor request input may reach a URLSession URL across files",
                "CWE-918",
            ),
        },
        sink_argument_indexes={"system": {"1"}, "popen": {"1"}, "data": {"1"}},
        sink_full_name_patterns={
            "data": re.compile(r"^(?:(?:Foundation|FoundationNetworking)\.)?URLSession\.data(?:\(|$|:)", re.IGNORECASE),
        },
        require_sql_keyword=False,
    )


def _extract_request_sql_flows(
    export_dir: Path,
    repo_path: Path,
    *,
    request_source: re.Pattern[str],
    sink_names: set[str],
    rule_id: str,
    rule_name: str,
    bound_argument: re.Pattern[str] | None = None,
    sql_argument_indexes: set[str] | None = None,
    require_sql_keyword: bool = True,
    sink_kinds: dict[str, tuple[str, str, str, str]] | None = None,
    sink_argument_indexes: dict[str, set[str]] | None = None,
    source_argument_indexes: dict[str, set[str]] | None = None,
    sink_full_name_patterns: dict[str, re.Pattern[str]] | None = None,
    sink_call_code_patterns: dict[str, re.Pattern[str]] | None = None,
) -> list[dict]:
    nodes: dict[str, dict] = {}
    edges: dict[str, list[tuple[str, str]]] = defaultdict(list)
    arguments: dict[str, list[str]] = defaultdict(list)
    edge_count = 0
    for data_path in _export_files(export_dir, "nodes_*_data.csv"):
        header = data_path.with_name(data_path.name.replace("_data.csv", "_header.csv"))
        for row in _rows(data_path, header) or ():
            node_id = row.get(":ID")
            if node_id and len(nodes) >= _MAX_CPG_NODES and node_id not in nodes:
                raise CPGExportLimitExceeded(f"Joern CPG node count exceeded {_MAX_CPG_NODES}")
            if node_id:
                _merge_node(nodes, node_id, {_property_name(key): value for key, value in row.items()})
    for kind in ("AST", "REACHING_DEF", "ARGUMENT"):
        for data_path in _export_files(export_dir, f"edges_{kind}_data.csv"):
            header = data_path.with_name(f"edges_{kind}_header.csv")
            for row in _rows(data_path, header) or ():
                start, end = row.get(":START_ID"), row.get(":END_ID")
                if not start or not end:
                    continue
                edges[kind].append((start, end))
                edge_count += 1
                if edge_count > _MAX_CPG_EDGES:
                    raise CPGExportLimitExceeded(f"Joern CPG edge count exceeded {_MAX_CPG_EDGES}")
                if kind == "ARGUMENT":
                    arguments[start].append(end)

    ast_children: dict[str, list[str]] = defaultdict(list)
    methods: dict[str, set[str]] = defaultdict(set)
    method_names: dict[str, set[str]] = defaultdict(set)
    formals: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for parent, child in edges["AST"]:
        ast_children[parent].append(child)
        method, parameter = nodes.get(parent, {}), nodes.get(child, {})
        if method.get(":LABEL") == "METHOD" and parameter.get(":LABEL") == "METHOD_PARAMETER_IN":
            try:
                formals[method.get("FULL_NAME", "")].append((int(parameter.get("INDEX", "0")), child))
            except ValueError:
                pass
    for node_id, node in nodes.items():
        if node.get(":LABEL") == "METHOD":
            is_local_definition = node.get("FILENAME") not in {None, "", "<empty>"}
            if node.get("FULL_NAME") and is_local_definition:
                methods[node["FULL_NAME"]].add(node_id)
            # Imported dynamic-dispatch stubs often share a source-level name
            # but have no filename. They are not local definitions and must
            # not make an otherwise unique helper appear ambiguous.
            if (is_local_definition and node.get("NAME")
                    and node.get("NAME") not in {"<program>", "<lambda>"}):
                method_names[node["NAME"]].add(node_id)

    flow_edges = list(edges["REACHING_DEF"])
    for call_id, call in nodes.items():
        if call.get(":LABEL") != "CALL":
            continue
        full_name = call.get("METHOD_FULL_NAME", "")
        candidates = methods.get(full_name, set())
        if not candidates:
            # Joern's JavaScript frontend qualifies imported calls with the
            # caller's file. Resolve only a globally unique local definition
            # with the same leaf name; ambiguous names stay unresolved.
            candidates = method_names.get(call.get("NAME", ""), set())
        if len(candidates) != 1:
            continue
        method_id = next(iter(candidates))
        method = nodes.get(method_id, {})
        formal_params = formals.get(method.get("FULL_NAME", ""), ())
        for argument_id in set(arguments.get(call_id, ())):
            try:
                index = int(nodes.get(argument_id, {}).get("ARGUMENT_INDEX", "0"))
            except ValueError:
                continue
            matches = {param for param_index, param in formal_params if param_index == index}
            if len(matches) == 1:
                flow_edges.append((argument_id, next(iter(matches))))

    sources: set[str] = set()
    for node_id, node in nodes.items():
        if node.get(":LABEL") not in {"CALL", "METHOD_PARAMETER_IN"}:
            continue
        if not request_source.search(node.get("CODE", "")):
            continue
        call_name = node.get("NAME", "").casefold() if node.get(":LABEL") == "CALL" else ""
        argument_indexes = (source_argument_indexes or {}).get(call_name)
        if argument_indexes:
            sources.update(
                argument_id
                for argument_id in arguments.get(node_id, ())
                if nodes.get(argument_id, {}).get("ARGUMENT_INDEX") in argument_indexes
            )
        else:
            sources.add(node_id)
    sql_operation = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE|REPLACE|ALTER|DROP|CREATE)\b", re.IGNORECASE)
    sinks: list[tuple[str, str, str, str, str, str]] = []
    for call_id, call in nodes.items():
        call_name = call.get("NAME", "").lower()
        if call.get(":LABEL") != "CALL" or call_name not in sink_names:
            continue
        sink_kind, selected_rule_id, selected_rule_name, cwe = (sink_kinds or {}).get(
            call_name,
            ("sql", rule_id, rule_name, "CWE-89"),
        )
        call_code_pattern = (sink_call_code_patterns or {}).get(call_name)
        if call_code_pattern is not None and not call_code_pattern.search(call.get("CODE", "")):
            continue
        command_api = bool(re.search(
            r"(?:^|[.:/])(?:child_process|node:child_process)\.exec(?:sync)?$|"
            r"(?:^|[.:/])(?:System\.Diagnostics\.)?Process\.Start(?:$|[:(])|"
            r"(?:^|[.:/])(?:std::process::)?Command(?:::|\.)new(?:$|[:(])|"
            r"(?:^|[.:/])(?:java\.lang\.)?Runtime\.exec(?:$|[:(])|"
            r"(?:^|[.:/])(?:java\.lang\.)?ProcessBuilder\.(?:<init>|command)(?:$|[:(])|"
            r"^(?:std::)?(?:system|popen)(?:$|[:(])|"
            r"^(?:php::|\\)?(?:system|exec|shell_exec|passthru|popen|proc_open)(?:$|[:(])|"
            r"^(?:Kernel|IO|Process)\.(?:system|exec|spawn|popen)(?:$|[:(])|"
            r"^(?:Darwin|Glibc)\.(?:system|popen)(?:$|[:(])",
            call.get("METHOD_FULL_NAME", ""),
            re.IGNORECASE,
        ))
        for argument_id in set(arguments.get(call_id, ())):
            argument = nodes.get(argument_id, {})
            selected_kind = sink_kind
            selected_id = selected_rule_id
            selected_name = selected_rule_name
            selected_cwe = cwe
            if selected_kind == "command" and not command_api:
                # Preserve database libraries whose raw SQL method is also
                # named `exec`, but do not treat unrelated exec methods as
                # shell execution.
                if call_name != "exec" or not sql_operation.search(argument.get("CODE", "")):
                    continue
                selected_kind, selected_id, selected_name, selected_cwe = (
                    "sql", rule_id, rule_name, "CWE-89"
                )
            if selected_kind in {"ssrf", "path"}:
                full_name_pattern = (sink_full_name_patterns or {}).get(call_name)
                if full_name_pattern is None or not full_name_pattern.search(
                    call.get("METHOD_FULL_NAME", "")
                ):
                    continue
            allowed_indexes = (sink_argument_indexes or {}).get(
                call_name, sql_argument_indexes or {"1"}
            )
            if argument.get("ARGUMENT_INDEX") not in allowed_indexes:
                continue
            if selected_kind == "sql" and require_sql_keyword and not sql_operation.search(argument.get("CODE", "")):
                continue
            if bound_argument and bound_argument.search(argument.get("CODE", "")):
                continue
            sinks.append((call_id, argument_id, selected_kind, selected_id, selected_name, selected_cwe))

    file_by_method: dict[str, str] = {}
    for data_path in _export_files(export_dir, "nodes_METHOD_data.csv"):
        header = data_path.with_name("nodes_METHOD_header.csv")
        for row in _rows(data_path, header) or ():
            method_id = row.get(":ID")
            filename = next((value for key, value in row.items() if _property_name(key) == "FILENAME"), "")
            if method_id and filename:
                file_by_method[method_id] = filename
    file_by_node: dict[str, str] = {}
    for method_id, filename in file_by_method.items():
        pending, seen = [method_id], set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            file_by_node.setdefault(current, filename)
            pending.extend(ast_children.get(current, ()))

    def location(node_id: str) -> dict | None:
        node = nodes.get(node_id, {})
        filename = node.get("FILENAME") or file_by_node.get(node_id)
        if not filename:
            return None
        path = Path(filename)
        if not path.is_absolute():
            path = repo_path / path
        try:
            relative = path.resolve().relative_to(repo_path.resolve()).as_posix()
        except (OSError, ValueError):
            return None
        try:
            line = int(node.get("LINE_NUMBER", "0"))
        except ValueError:
            line = 0
        result = {"file": relative, "message": str(node.get("CODE", ""))[:1000]}
        if line > 0:
            result["line"] = line
        try:
            column = int(node.get("COLUMN_NUMBER", "0"))
        except ValueError:
            column = 0
        if column > 0:
            result["column"] = column
        return result

    reverse: dict[str, list[str]] = defaultdict(list)
    for start, end in flow_edges:
        reverse[end].append(start)
    output: list[dict] = []
    seen_paths: dict[tuple[str, int | None, str, int | None, int | None, str], int] = {}
    for sink_call, sink_argument, sink_kind, selected_rule_id, selected_rule_name, cwe in sinks:
        queue = deque([sink_argument])
        next_node: dict[str, str | None] = {sink_argument: None}
        found: list[str] = []
        while queue and len(next_node) <= _MAX_CPG_NODES:
            current = queue.popleft()
            if current in sources:
                found.append(current)
            for predecessor in reverse.get(current, ()):
                if predecessor not in next_node:
                    next_node[predecessor] = current
                    queue.append(predecessor)
        for source_id in sorted(found, key=lambda node_id: (location(node_id) or {}).get("line", 0)):
            cursor: str | None = source_id
            node_path: list[str] = []
            while cursor is not None:
                node_path.append(cursor)
                cursor = next_node.get(cursor)
            locations = [location(node_id) for node_id in node_path]
            locations = [item for item in locations if item is not None]
            if len(locations) < 2 or locations[0]["file"] == locations[-1]["file"]:
                continue
            sink_location = location(sink_call)
            if sink_location is None:
                continue
            identity = (
                locations[0]["file"], locations[0].get("line"),
                sink_location["file"], sink_location.get("line"), sink_location.get("column"),
                selected_rule_id,
            )
            candidate = {
                "tool": "joern", "rule_id": selected_rule_id,
                "rule_name": selected_rule_name,
                "level": "warning",
                "message": (
                    "A request-derived value reaches a shell-execution argument through a resolved local helper."
                    if sink_kind == "command"
                    else "A request-derived value reaches an HTTP client URL through a resolved local helper."
                    if sink_kind == "ssrf"
                    else "A request-derived value reaches a filesystem path through a resolved local helper."
                    if sink_kind == "path"
                    else "A request-derived value reaches a SQL-like database call through a resolved local helper."
                ),
                "source": locations[0], "hops": locations[1:-1], "sink": sink_location,
                "confidence": "low", "evidence_type": "cross_file_candidate",
                "cwe": cwe,
            }
            previous_index = seen_paths.get(identity)
            if previous_index is not None:
                previous = output[previous_index]
                if len(candidate["source"]["message"]) > len(previous["source"]["message"]):
                    output[previous_index] = candidate
                continue
            seen_paths[identity] = len(output)
            output.append(candidate)
            if len(output) >= _MAX_FLOW_PATHS:
                return output
    return output
