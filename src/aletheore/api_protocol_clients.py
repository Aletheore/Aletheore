"""Static links from generated protocol client calls to contract operations."""
from __future__ import annotations

import posixpath
import re
import posixpath
from pathlib import Path

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.detect import _iter_source_files
from aletheore.api_protocols import _matching, _tokens

_MAX_BYTES = 2 * 1024 * 1024
_MAX_FILES = 50_000
_MAX_LINKS = 50_000
_RECEIVER = re.compile(r"\b([A-Za-z_$][\w$]*)\s*(?:\.|->)\s*([A-Za-z_$][\w$]*)\s*(?:Async)?\s*\(")
_CLIENT_MARKER = re.compile(r"grpc|protobuf|tonic|proto\.[A-Za-z_]*Client|\b(?:stub|client|blockingStub|futureStub|asyncStub)\b", re.I)
_GRAPHQL_SUFFIXES = {".graphql", ".graphqls", ".gql"}
_GRAPHQL_TAG = re.compile(r"\b(?:gql|graphql)\s*`([^`]*)`", re.S)
_GRAPHQL_CALL = re.compile(r"\b(?:gql|graphql)\s*\(\s*(\"\"\"[\s\S]*?\"\"\"|'''[\s\S]*?'''|\"[^\"\\\\]*\"|'[^'\\\\]*')\s*\)", re.S)
_GRAPHQL_IMPORT = re.compile(r'''(?m)^\s*#\s*import\s+["']([^"']+)["']''')
_GRAPHQL_JS_IMPORT = re.compile(r'''(?m)^\s*import\s*\{([^{}]+)\}\s*from\s*["']([^"']+)["']''')
_GRAPHQL_JS_DEFAULT_IMPORT = re.compile(r'''(?m)^\s*import\s+([A-Za-z_$][\w$]*)\s+from\s*["']([^"']+)["']''')
_GRAPHQL_JS_REEXPORT = re.compile(r'''(?m)^\s*export\s*\{([^{}]+)\}\s*from\s*["']([^"']+)["']''')
_GRAPHQL_JS_EXPORT_ALL = re.compile(r'''(?m)^\s*export\s*\*\s*from\s*["']([^"']+)["']''')
_MAX_GRAPHQL_IMPORTS = 256


def _canonical(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def _grpc_receiver_services(source: str, services: dict[str, str | None],
                           java_packages: dict[str, str | None] | None = None,
                           csharp_namespaces: dict[str, str | None] | None = None,
                           php_namespaces: dict[str, str | None] | None = None,
                           proto_files: dict[str, set[str]] | None = None) -> dict[str, str]:
    """Bind generated client receivers to a unique local protobuf service type."""
    leaves: dict[str, set[str]] = {}
    all_proto_files = {proto_file for files in (proto_files or {}).values() for proto_file in files}
    proto_stem_counts = {}
    for proto_file in all_proto_files:
        stem = Path(proto_file).stem
        proto_stem_counts[stem] = proto_stem_counts.get(stem, 0) + 1
    for service in services:
        leaf = service.rsplit(".", 1)[-1]
        leaves.setdefault(leaf, set()).add(service)
    bindings, conflicts = {}, set()
    go_imports = {}
    for match in re.finditer(r'''(?m)^\s*(?:(?P<alias>[A-Za-z_]\w*)\s+)?["'](?P<path>[^"']+)["']''', source):
        path = match.group('path')
        explicit_alias = match.group('alias')
        package_name = path.rsplit('/', 1)[-1]
        go_imports[explicit_alias or package_name] = path
    for service, go_package in services.items():
        if not go_package:
            continue
        package_path, _, package_alias = go_package.partition(';')
        leaf = service.rsplit('.', 1)[-1]
        escaped = re.escape(leaf)
        expected_aliases = {alias for alias, path in go_imports.items() if path == package_path}
        if package_alias and any(path == package_path for path in go_imports.values()):
            expected_aliases.add(package_alias)
        for alias in expected_aliases:
            constructor = re.compile(
                rf"\b([A-Za-z_$][\w$]*)\s*:?=\s*{re.escape(alias)}\.New{escaped}(?:Grpc)?Client\s*\(", re.M)
            for match in constructor.finditer(source):
                receiver = match.group(1)
                if receiver in bindings and bindings[receiver] != service:
                    conflicts.add(receiver)
                bindings[receiver] = service
    imported_java_types = set(re.findall(r'(?m)^\s*import\s+([\w.$]+)\s*;', source))
    for service, java_package in (java_packages or {}).items():
        if not java_package:
            continue
        leaf = service.rsplit('.', 1)[-1]
        generated_type = f"{java_package}.{leaf}Grpc"
        if generated_type not in imported_java_types:
            continue
        constructor = re.compile(
            rf"\b([A-Za-z_$][\w$]*)\s*=\s*(?:{re.escape(leaf)}Grpc|"
            rf"{re.escape(generated_type)})\.new(?:Blocking|Future|Async)?Stub\s*\(")
        for match in constructor.finditer(source):
            receiver = match.group(1)
            if receiver in bindings and bindings[receiver] != service:
                conflicts.add(receiver)
            bindings[receiver] = service
    # grpc-kotlin generates FooGrpcKt.FooCoroutineStub alongside Java stubs.
    # Bind only when the generated type is imported from this service's unique
    # java_package, so same-named services retain their package identity.
    kotlin_imported_types = {}
    for match in re.finditer(r'(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?', source):
        imported_type, alias = match.groups()
        kotlin_imported_types[imported_type] = alias or imported_type.rsplit('.', 1)[-1]
    for service, java_package in (java_packages or {}).items():
        if not java_package:
            continue
        leaf = service.rsplit('.', 1)[-1]
        generated = f'{java_package}.{leaf}GrpcKt.{leaf}CoroutineStub'
        alias = kotlin_imported_types.get(generated)
        if not alias:
            continue
        constructor = re.compile(
            rf'\b(?:val|var)\s+([A-Za-z_$][\w$]*)\s*=\s*{re.escape(alias)}\s*\(')
        for match in constructor.finditer(source):
            receiver = match.group(1)
            if receiver in bindings and bindings[receiver] != service:
                conflicts.add(receiver)
            bindings[receiver] = service
    imported_csharp_namespaces = {}
    for match in re.finditer(r'(?m)^\s*using\s+(?:(\w+)\s*=\s*)?([\w.]+)\s*;', source):
        imported_csharp_namespaces[match.group(2)] = match.group(1)
    for service, namespace in (csharp_namespaces or {}).items():
        if not namespace:
            continue
        leaf = service.rsplit('.', 1)[-1]
        alias = imported_csharp_namespaces.get(namespace)
        qualified_names = {f"{namespace}.{leaf}.{leaf}Client"}
        if alias:
            qualified_names.add(f"{alias}.{leaf}.{leaf}Client")
        elif namespace in imported_csharp_namespaces:
            qualified_names.add(f"{leaf}.{leaf}Client")
        for qualified in qualified_names:
            constructor = re.compile(
                rf"\b(?:var\s+|[A-Za-z_$][\w.$<>?]*\s+)?([A-Za-z_$][\w$]*)\s*=\s*"
                rf"new\s+{re.escape(qualified)}\s*\(")
            for match in constructor.finditer(source):
                receiver = match.group(1)
                if receiver in bindings and bindings[receiver] != service:
                    conflicts.add(receiver)
                bindings[receiver] = service
    imported_php_types = {}
    for match in re.finditer(r'(?m)^\s*use\s+\\?([\\\\\w]+)(?:\s+as\s+(\w+))?\s*;', source):
        imported_php_types[match.group(1).lstrip('\\')] = match.group(2)
    for service, namespace in (php_namespaces or {}).items():
        if not namespace:
            continue
        leaf = service.rsplit('.', 1)[-1]
        full_type = f"{namespace}\\{leaf}Client"
        alias = imported_php_types.get(full_type)
        names = {full_type}
        if alias:
            names.add(alias)
        alternatives = '|'.join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        constructor = re.compile(
            rf"\$([A-Za-z_]\w*)\s*=\s*new\s+\\?(?:{alternatives})\s*\(")
        for match in constructor.finditer(source):
            receiver = match.group(1)
            if receiver in bindings and bindings[receiver] != service:
                conflicts.add(receiver)
            bindings[receiver] = service
    from_imports = list(re.finditer(r'(?m)^\s*from\s+([\w.]+)\s+import\s+([^\n#]+)', source))
    for service, files in (proto_files or {}).items():
        leaf = service.rsplit('.', 1)[-1]
        stub = f"{leaf}Stub"
        modules = set()
        for proto_file in files:
            proto_path = Path(proto_file)
            module_parts = [*proto_path.with_suffix('').parts[:-1], proto_path.stem + '_pb2_grpc']
            modules.add('.'.join(module_parts))
            if proto_stem_counts.get(proto_path.stem) == 1:
                modules.add(proto_path.stem + '_pb2_grpc')
        for match in from_imports:
            module, imported = match.groups()
            if module not in modules:
                continue
            for symbol in imported.strip().strip('()').split(','):
                symbol_match = re.fullmatch(r'\s*([A-Za-z_]\w*)(?:\s+as\s+([A-Za-z_]\w*))?\s*', symbol)
                if not symbol_match or symbol_match.group(1) != stub:
                    continue
                constructor_name = symbol_match.group(2) or stub
                constructor = re.compile(rf"\b([A-Za-z_$][\w$]*)\s*=\s*{re.escape(constructor_name)}\s*\(")
                for call in constructor.finditer(source):
                    receiver = call.group(1)
                    if receiver in bindings and bindings[receiver] != service:
                        conflicts.add(receiver)
                    bindings[receiver] = service
    for service, files in (proto_files or {}).items():
        leaf = service.rsplit('.', 1)[-1]
        package = service.rpartition('.')[0]
        rust_package = package.replace('.', '::')
        snake_leaf = re.sub(r'(?<!^)(?=[A-Z])', '_', leaf).lower()
        rust_module = f"{rust_package}::{snake_leaf}_client::{leaf}Client" if rust_package else f"{snake_leaf}_client::{leaf}Client"
        aliases = {rust_module.rsplit('::', 1)[-1]}
        imported = re.search(rf'(?m)^\s*use\s+{re.escape(rust_module)}(?:\s+as\s+(\w+))?\s*;', source)
        if imported:
            aliases.add(imported.group(1) or aliases.copy().pop())
        for alias in aliases:
            constructor = re.compile(
                rf"\b(?:let\s+(?:mut\s+)?)?([A-Za-z_$][\w$]*)\s*=\s*"
                rf"{re.escape(alias)}::new\s*\(")
            for match in constructor.finditer(source):
                receiver = match.group(1)
                if receiver in bindings and bindings[receiver] != service:
                    conflicts.add(receiver)
                bindings[receiver] = service
        full_constructor = re.compile(
            rf"\b(?:let\s+(?:mut\s+)?)?([A-Za-z_$][\w$]*)\s*=\s*"
            rf"{re.escape(rust_module)}::new\s*\(")
        for match in full_constructor.finditer(source):
            receiver = match.group(1)
            if receiver in bindings and bindings[receiver] != service:
                conflicts.add(receiver)
            bindings[receiver] = service
    # gRPC Swift 2 generates a service-scoped `Service.Client` and wraps the
    # raw client with `Client(wrapping:)`; bind only unique service leaves.
    if re.search(r'(?m)^\s*import\s+GRPCCore\b', source):
        for leaf, matches in leaves.items():
            if len(matches) != 1:
                continue
            service = next(iter(matches))
            constructor = re.compile(
                rf'\b(?:let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*{re.escape(leaf)}\.Client\s*\(\s*wrapping\s*:')
            for match in constructor.finditer(source):
                receiver = match.group(1)
                if receiver in bindings and bindings[receiver] != service:
                    conflicts.add(receiver)
                bindings[receiver] = service
    for service, files in (proto_files or {}).items():
        leaf = service.rsplit('.', 1)[-1]
        client_type = f"{leaf}Client"
        module_paths = set()
        for proto_file in files:
            proto_path = Path(proto_file).with_suffix('').as_posix()
            proto_path = proto_path.removeprefix('./')
            stem = Path(proto_file).stem
            for suffix in ('_grpc_pb', '_grpc_web_pb', '_grpc', '_pb'):
                module_paths.add(proto_path + suffix)
                if proto_stem_counts.get(stem) == 1:
                    module_paths.add(stem + suffix)
        imports = re.finditer(r'''(?m)^\s*import\s*\{([^}]+)\}\s*from\s*["']([^"']+)["']''', source)
        aliases = set()
        for imported in imports:
            symbols, module_path = imported.groups()
            normalized_path = module_path.removeprefix('./').removesuffix('.js').removesuffix('.ts')
            if not any(normalized_path == expected or normalized_path.endswith('/' + expected)
                       for expected in module_paths):
                continue
            for symbol in symbols.split(','):
                match = re.fullmatch(rf"\s*{re.escape(client_type)}(?:\s+as\s+(\w+))?\s*", symbol)
                if match:
                    aliases.add(match.group(1) or client_type)
        for alias in aliases:
            constructor = re.compile(
                rf"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*new\s+"
                rf"{re.escape(alias)}\s*\(")
            for match in constructor.finditer(source):
                receiver = match.group(1)
                if receiver in bindings and bindings[receiver] != service:
                    conflicts.add(receiver)
                bindings[receiver] = service
    for service in services:
        leaf = service.rsplit('.', 1)[-1]
        package = service.rpartition('.')[0]
        cpp_type = '::'.join([*package.split('.'), leaf]) if package else leaf
        constructor = re.compile(
            rf"\b([A-Za-z_$][\w$]*)\s*=\s*{re.escape(cpp_type)}::NewStub\s*\(")
        for match in constructor.finditer(source):
            receiver = match.group(1)
            if receiver in bindings and bindings[receiver] != service:
                conflicts.add(receiver)
            bindings[receiver] = service
    for service, files in (proto_files or {}).items():
        leaf = service.rsplit('.', 1)[-1]
        package_modules = [part[:1].upper() + part[1:] for part in service.rpartition('.')[0].split('.') if part]
        ruby_type = '::'.join([*package_modules, leaf, 'Stub'])
        required_modules = set()
        for proto_file in files:
            proto_path = Path(proto_file)
            module_path = proto_path.with_suffix('').as_posix() + '_services_pb'
            required_modules.add(module_path.removeprefix('./'))
            if proto_stem_counts.get(proto_path.stem) == 1:
                required_modules.add(proto_path.stem + '_services_pb')
        imported = {match.group(1).removeprefix('./').removesuffix('.rb')
                    for match in re.finditer(r'''(?m)^\s*require\s*["']([^"']+)["']''', source)}
        if not any(module in imported for module in required_modules):
            continue
        constructor = re.compile(
            rf"\b([A-Za-z_$][\w$]*)\s*=\s*{re.escape(ruby_type)}\.new\s*\(")
        for match in constructor.finditer(source):
            receiver = match.group(1)
            if receiver in bindings and bindings[receiver] != service:
                conflicts.add(receiver)
            bindings[receiver] = service
    for leaf, matches in leaves.items():
        if len(matches) != 1:
            continue
        escaped = re.escape(leaf)
        generated = rf"(?:{escaped}(?:Grpc\.)?\.(?:new(?:Blocking|Future|Async)?Stub)|{escaped}(?:Grpc)?(?:Blocking|Future|Async)?(?:Stub|Client))"
        assignment = re.compile(
            rf"\b(?:var\s+|let\s+(?:mut\s+)?|const\s+|final\s+)?"
            rf"([A-Za-z_$][\w$]*)\s*(?::\s*[^=;\n]+)?\s*(?::=|=)\s*"
            rf"(?:new\s+)?(?:[A-Za-z_$][\w$]*\.)*{generated}\s*(?:\(|\{{|::new\b)", re.M)
        typed = re.compile(
            rf"\b(?:var|let|final|const)\s+([A-Za-z_$][\w$]*)\s+"
            rf"(?:\*\s*)?(?:[A-Za-z_$][\w$]*\.)*{escaped}(?:Grpc)?(?:Blocking|Future|Async)?(?:Stub|Client)\b"
        )
        go_constructor = re.compile(
            rf"\b([A-Za-z_$][\w$]*)\s*:?=\s*(?:[A-Za-z_$][\w$]*\.)?"
            rf"New{escaped}(?:Grpc)?Client\s*\(", re.M)
        for pattern in (assignment, typed, go_constructor):
            for match in pattern.finditer(source):
                receiver = match.group(1)
                if receiver in bindings and bindings[receiver] != next(iter(matches)):
                    conflicts.add(receiver)
                bindings[receiver] = next(iter(matches))
    for receiver in conflicts:
        bindings.pop(receiver, None)
    return bindings


def map_grpc_clients(repo: Path, endpoints: dict, ignored_paths=None) -> dict:
    contracts = [endpoint for endpoint in endpoints.get("endpoints", [])
                 if endpoint.get("protocol") == "rpc" and endpoint.get("framework") == "protobuf"]
    by_method: dict[str, list[dict]] = {}
    for endpoint in contracts:
        rpc = (endpoint.get("operationId") or endpoint.get("handler") or "").rsplit(".", 1)[-1]
        if rpc:
            by_method.setdefault(_canonical(rpc), []).append(endpoint)

    calls, links, skipped = [], [], []
    service_package_values: dict[str, set[str | None]] = {}
    for endpoint in contracts:
        if endpoint.get("service"):
            service_package_values.setdefault(str(endpoint["service"]), set()).add(endpoint.get("go_package"))
    service_names = {service: next(iter(packages)) if len(packages) == 1 else None
                     for service, packages in service_package_values.items()}
    service_java_packages = {}
    for endpoint in contracts:
        service = str(endpoint.get("service") or "")
        if service:
            service_java_packages.setdefault(service, set()).add(endpoint.get("java_package"))
    service_java_packages = {service: next(iter(packages)) if len(packages) == 1 else None
                             for service, packages in service_java_packages.items()}
    service_csharp_namespaces = {}
    for endpoint in contracts:
        service = str(endpoint.get("service") or "")
        if service:
            service_csharp_namespaces.setdefault(service, set()).add(endpoint.get("csharp_namespace"))
    service_csharp_namespaces = {service: next(iter(packages)) if len(packages) == 1 else None
                                 for service, packages in service_csharp_namespaces.items()}
    service_php_namespaces = {}
    for endpoint in contracts:
        service = str(endpoint.get("service") or "")
        if service:
            service_php_namespaces.setdefault(service, set()).add(endpoint.get("php_namespace"))
    service_php_namespaces = {service: next(iter(packages)) if len(packages) == 1 else None
                              for service, packages in service_php_namespaces.items()}
    service_proto_files = {}
    for endpoint in contracts:
        service = str(endpoint.get("service") or "")
        if service and endpoint.get("file"):
            service_proto_files.setdefault(service, set()).add(str(endpoint["file"]))
    candidates_seen, truncated = 0, False
    for path in _iter_source_files(repo, ignored_paths):
        if path.suffix.casefold() == ".proto":
            continue
        if candidates_seen >= _MAX_FILES or len(links) >= _MAX_LINKS or len(calls) >= _MAX_LINKS:
            truncated = True
            break
        candidates_seen += 1
        rel = path.relative_to(repo).as_posix()
        try:
            if path.stat().st_size > _MAX_BYTES:
                skipped.append({"file": rel, "reason": "file too large"})
                continue
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            skipped.append({"file": rel, "reason": "unreadable"})
            continue
        text = source.decode("utf-8", "replace")
        if not _CLIENT_MARKER.search(text):
            continue
        receiver_services = _grpc_receiver_services(text, service_names, service_java_packages,
                                                     service_csharp_namespaces, service_php_namespaces,
                                                     service_proto_files)
        for match in _RECEIVER.finditer(text):
            if (re.fullmatch(r"New[A-Za-z_$][\w$]*(?:Grpc)?Client", match.group(2))
                    or re.fullmatch(r"new(?:Blocking|Future|Async)?Stub", match.group(2))
                    or re.fullmatch(r"[A-Za-z_$][\w$]*(?:Grpc)?Client", match.group(2))
                    or (match.group(2) == 'Client' and re.match(
                        r'[A-Za-z_$][\w$]*\.Client\s*\(\s*wrapping\s*:', text[match.start():]))
                    or match.group(2) == 'new'):
                continue
            key = _canonical(match.group(2))
            # C# generated clients commonly append Async; retain exact RPC name
            # matching after removing only that generated suffix.
            if key.endswith("async"):
                key = key[:-5]
            receiver = match.group(1)
            service_hint = receiver_services.get(receiver)
            targets = by_method.get(key, [])
            if service_hint:
                targets = [target for target in targets if target.get("service") == service_hint]
            if not targets and match.group(1).casefold() in {"grpc", "tonic", "proto", "protobuf"}:
                continue
            if len(links) >= _MAX_LINKS or len(calls) >= _MAX_LINKS:
                truncated = True
                break
            line = text.count("\n", 0, match.start()) + 1
            call = {"file": rel, "line": line, "column": match.start(2) - text.rfind("\n", 0, match.start(2)),
                    "receiver": receiver, "method": match.group(2),
                    "rpc": targets[0].get("operationId") if targets else match.group(2),
                    "service_hint": service_hint,
                    "service_identity": "generated-client-type-candidate" if service_hint else "not-established",
                    "source": "generated-client-call-candidate", "confidence": "inferred",
                    "evidence_type": "static", "note": "generated RPC method name suggests this contract operation; a recognized generated receiver type narrows the service candidate, but runtime target and invocation are not verified"}
            calls.append(call)
            if not targets:
                continue
            for endpoint in targets:
                links.append({"call_file": rel, "call_line": line, "call_column": call["column"],
                              "receiver": receiver, "call_method": match.group(2), "service_hint": service_hint,
                              "contract_file": endpoint["file"], "contract_line": endpoint["line"],
                              "service": endpoint.get("service"), "rpc": endpoint.get("operationId"),
                              "evidence_type": "contract-candidate", "source": call["source"],
                              "confidence": "inferred", "ambiguous": len(targets) > 1 or not service_hint,
                              "service_identity": "generated-client-type-candidate" if service_hint else "not-established",
                              "note": call["note"]})
    calls.sort(key=lambda row: (row["file"], row["line"], row["column"], row["method"]))
    links.sort(key=lambda row: (row["call_file"], row["call_line"], row["contract_file"], row["contract_line"]))
    return {"checked": True, "grpc_calls": calls, "grpc_matches": links,
            "coverage": {"contract_operations": len(contracts), "source_files_seen": candidates_seen,
                         "truncated": truncated,
                         "skipped_files": skipped,
                         "limitations": "Generated method-name matches are static candidates. Recognized local generated client types narrow the service candidate; dynamic dispatch, runtime destination and invocation are not established."}}


def _graphql_root_selection(tokens, opening: int, closing: int):
    """Return direct root fields and named fragment spreads for a selection."""
    fields, spreads = [], []
    cursor, depth = opening + 1, 1
    while cursor < closing:
        token = tokens[cursor][0]
        if depth == 1 and token == "@":  # nosec B105 - a parser token, not a password
            cursor += 1
            if cursor < closing and re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", tokens[cursor][0]):
                cursor += 1
            if cursor < closing and tokens[cursor][0] == "(":
                end = _matching(tokens, cursor, "(", ")")
                cursor = end + 1 if end is not None else cursor + 1
            continue
        if depth == 1 and token == "(":  # nosec B105 - a parser token, not a password
            end = _matching(tokens, cursor, "(", ")")
            cursor = end + 1 if end is not None else cursor + 1
            continue
        if token == "." and cursor + 2 < closing and all(tokens[cursor + offset][0] == "." for offset in range(3)):  # nosec B105 - a parser token, not a password
            nxt = tokens[cursor + 3][0] if cursor + 3 < closing else None
            if nxt == "on" and cursor + 4 < closing and re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", tokens[cursor + 4][0]):
                cursor += 5
                while cursor < closing and tokens[cursor][0] == "@":
                    cursor += 1
                    if cursor < closing and re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", tokens[cursor][0]):
                        cursor += 1
                    if cursor < closing and tokens[cursor][0] == "(":
                        end = _matching(tokens, cursor, "(", ")")
                        cursor = end + 1 if end is not None else cursor + 1
                if cursor < closing and tokens[cursor][0] == "{":
                    inline_end = _matching(tokens, cursor, "{", "}")
                    if inline_end is not None:
                        if depth == 1:
                            sub_fields, sub_spreads = _graphql_root_selection(tokens, cursor, inline_end)
                            fields.extend(sub_fields)
                            spreads.extend(sub_spreads)
                        cursor = inline_end + 1
                continue
            if nxt == "{":
                inline_end = _matching(tokens, cursor + 3, "{", "}")
                if inline_end is not None:
                    if depth == 1:
                        sub_fields, sub_spreads = _graphql_root_selection(tokens, cursor + 3, inline_end)
                        fields.extend(sub_fields)
                        spreads.extend(sub_spreads)
                    cursor = inline_end + 1
                    continue
            if nxt is not None and re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", nxt):
                if depth == 1:
                    spreads.append(nxt)
                cursor += 4
            else:
                cursor += 3
            continue
        if token == "{":  # nosec B105 - a parser token, not a password
            depth += 1
            cursor += 1
            continue
        if token == "}":  # nosec B105 - a parser token, not a password
            depth -= 1
            cursor += 1
            continue
        if depth != 1 or not re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", token) or token.startswith("__"):
            cursor += 1
            continue
        field = token
        if cursor + 2 < closing and tokens[cursor + 1][0] == ":":
            field = tokens[cursor + 2][0]
            cursor += 2
        after = cursor + 1
        if after < closing and tokens[after][0] == "(":
            end = _matching(tokens, after, "(", ")")
            if end is None:
                cursor += 1
                continue
            after = end + 1
        fields.append((field, tokens[cursor][1]))
        cursor = after
    return fields, spreads


def _graphql_fragment_definitions(document: str):
    tokens = _tokens(document)
    if len(tokens) > 500_000:
        return {}
    fragments = {}
    for fragment_index, token in enumerate(tokens):
        if token[0] != "fragment":
            continue
        opening = next((j for j in range(fragment_index + 1, min(fragment_index + 20, len(tokens)))
                        if tokens[j][0] == "{"), None)
        closing = _matching(tokens, opening, "{", "}") if opening is not None else None
        if opening is None or closing is None or fragment_index + 1 >= len(tokens):
            continue
        fields, spreads = _graphql_root_selection(tokens, opening, closing)
        fragments[tokens[fragment_index + 1][0]] = (fields, spreads)
    return fragments


def _graphql_fields(document: str, imported_fragments=None, unresolved_spreads=None) -> list[tuple[str, str, int]]:
    """Return root selection fields, expanding local and repository fragment definitions."""
    tokens = _tokens(document)
    if len(tokens) > 500_000:
        return []
    fragments = dict(imported_fragments or {})
    fragments.update(_graphql_fragment_definitions(document))
    definition_openings = set()
    for definition_index, token in enumerate(tokens):
        if token[0] not in {"fragment", "type", "interface", "input", "enum", "schema"}:
            continue
        limit = min(definition_index + 20, len(tokens))
        opening = next((j for j in range(definition_index + 1, limit) if tokens[j][0] == "{"), None)
        if opening is None:
            continue
        if token[0] == "schema" or token[0] == "fragment" or (
                definition_index + 1 < opening
                and re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", tokens[definition_index + 1][0])):
            definition_openings.add(opening)
    result = []
    index = 0
    while index < len(tokens):
        value = tokens[index][0]
        if value == "{" and index in definition_openings:
            closing = _matching(tokens, index, "{", "}")
            index = closing + 1 if closing is not None else index + 1
            continue
        if value not in {"query", "mutation", "subscription", "{"}:
            index += 1
            continue
        operation = "QUERY" if value == "{" else value.upper()
        opening = index if value == "{" else index + 1
        while value != "{" and opening < len(tokens):
            current = tokens[opening][0]
            if current in {"query", "mutation", "subscription"}:
                break
            if current == "(":
                end = _matching(tokens, opening, "(", ")")
                opening = end + 1 if end is not None else opening + 1
                continue
            if current == "@":
                opening += 1
                if opening < len(tokens) and re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", tokens[opening][0]):
                    opening += 1
                if opening < len(tokens) and tokens[opening][0] == "(":
                    end = _matching(tokens, opening, "(", ")")
                    opening = end + 1 if end is not None else opening + 1
                continue
            if current == "{":
                break
            opening += 1
        if opening >= len(tokens) or tokens[opening][0] != "{":
            index += 1
            continue
        closing = _matching(tokens, opening, "{", "}")
        if closing is None:
            index += 1
            continue
        fields, spreads = _graphql_root_selection(tokens, opening, closing)
        expanded, visited = [], set()
        pending = list(spreads)
        while pending:
            name = pending.pop()
            if name in visited:
                continue
            visited.add(name)
            fragment = fragments.get(name)
            if fragment is None:
                if unresolved_spreads is not None:
                    unresolved_spreads.append(name)
                continue
            fragment_fields, nested = fragment
            expanded.extend(fragment_fields)
            pending.extend(nested)
        result.extend((operation, field, line) for field, line in [*fields, *expanded])
        index = closing + 1
    return result


def _graphql_documents(text: str, suffix: str):
    if suffix in _GRAPHQL_SUFFIXES:
        yield text, 0, "graphql-document"
    for match in _GRAPHQL_TAG.finditer(text):
        document = match.group(1)
        # graphql-tag composes documents through JavaScript template
        # interpolations such as `${UserFields}`. The GraphQL text still
        # contains the fragment spread; remove only the JS expression so the
        # repository fragment index can resolve that spread.
        document = re.sub(r'\$\{[^{}]*\}', '', document)
        if "${" not in document:
            yield document, text.count("\n", 0, match.start(1)), "graphql-tag"
    for match in _GRAPHQL_CALL.finditer(text):
        value = match.group(1)
        document = value[3:-3] if value.startswith(('"""', "'''")) else value[1:-1]
        yield document, text.count("\n", 0, match.start(1)), "graphql-call"


def map_graphql_clients(repo: Path, endpoints: dict, ignored_paths=None) -> dict:
    contracts = [endpoint for endpoint in endpoints.get("endpoints", [])
                 if endpoint.get("protocol") == "graphql" and endpoint.get("framework") == "graphql_schema"]
    by_field: dict[tuple[str, str], list[dict]] = {}
    for endpoint in contracts:
        handler = endpoint.get("handler") or ""
        field = handler.rsplit(".", 1)[-1]
        by_field.setdefault(((endpoint.get("method") or "QUERY").upper(), field), []).append(endpoint)

    calls, links, skipped, unresolved_imports = [], [], [], []
    documents_seen, operations_seen, truncated = 0, 0, False
    source_files = list(_iter_source_files(repo, ignored_paths))
    graphql_sources = {}
    for candidate in source_files:
        if candidate.suffix.casefold() not in _GRAPHQL_SUFFIXES:
            continue
        rel = candidate.relative_to(repo).as_posix()
        try:
            if candidate.stat().st_size <= _MAX_BYTES:
                data = read_bytes_or_none(candidate)
                if data is not None:
                    graphql_sources[rel] = data.decode("utf-8", "replace")
        except OSError:
            pass

    source_set = set(graphql_sources)
    fragment_candidates = {}
    source_fragment_candidates = {}
    # Make standalone GraphQL documents importable from JS/TS modules too.
    source_texts = dict(graphql_sources)
    for relative, document_text in graphql_sources.items():
        for name, definition in _graphql_fragment_definitions(document_text).items():
            fragment_candidates.setdefault(name, []).append(definition)
            source_fragment_candidates.setdefault(relative, {}).setdefault(name, []).append(definition)
    # GraphQL documents are often kept in gql templates beside application
    # source rather than in standalone .graphql files. Include those documents
    # in the same uniqueness index so imported fragment spreads can resolve.
    for candidate in source_files:
        if candidate.suffix.casefold() in _GRAPHQL_SUFFIXES:
            continue
        try:
            if candidate.stat().st_size > _MAX_BYTES:
                continue
            data = read_bytes_or_none(candidate)
        except OSError:
            data = None
        if data is None:
            continue
        text = data.decode('utf-8', 'replace')
        rel = candidate.relative_to(repo).as_posix()
        source_texts[rel] = text
        for document, _, _ in _graphql_documents(text, candidate.suffix.casefold()):
            for name, definition in _graphql_fragment_definitions(document).items():
                fragment_candidates.setdefault(name, []).append(definition)
                source_fragment_candidates.setdefault(rel, {}).setdefault(name, []).append(definition)
    global_fragments = {name: definitions[0] for name, definitions in fragment_candidates.items() if len(definitions) == 1}
    ambiguous_fragments = {name for name, definitions in fragment_candidates.items() if len(definitions) > 1}
    source_fragments = {
        relative: {name: definitions[0] for name, definitions in definitions_by_name.items() if len(definitions) == 1}
        for relative, definitions_by_name in source_fragment_candidates.items()
    }

    def resolve_source_fragment(relative, name, visiting=frozenset(), budget=None):
        """Follow bounded, repository-local ES module re-exports to one definition."""
        key = (relative, name)
        if key in visiting:
            return None
        definition = source_fragments.get(relative, {}).get(name)
        if definition is not None:
            return definition
        budget = [0] if budget is None else budget
        budget[0] += 1
        if budget[0] > _MAX_GRAPHQL_IMPORTS:
            return None
        extensions = ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts',
                      '.vue', '.svelte', '.graphql', '.graphqls', '.gql')
        found = []

        def local_target(reference):
            if not reference.startswith('.') or '\\' in reference:
                return None
            base = posixpath.normpath(posixpath.join(posixpath.dirname(relative), reference))
            if base == '..' or base.startswith('../'):
                return None
            options = [base] if Path(base).suffix else [base + ext for ext in extensions]
            options.extend(f'{base}/index{ext}' for ext in extensions)
            return next((item for item in options if item in source_texts), None)

        source_text = source_texts.get(relative, '')
        for match in _GRAPHQL_JS_REEXPORT.finditer(source_text):
            members, reference = match.groups()
            target = local_target(reference)
            if target is None:
                continue
            for member in members.split(','):
                parsed = re.fullmatch(r'\s*([A-Za-z_$][\w$]*)(?:\s+as\s+([A-Za-z_$][\w$]*))?\s*', member)
                if parsed and (parsed.group(2) or parsed.group(1)) == name:
                    item = resolve_source_fragment(target, parsed.group(1), visiting | {key}, budget)
                    if item is not None:
                        found.append(item)
        for match in _GRAPHQL_JS_EXPORT_ALL.finditer(source_text):
            target = local_target(match.group(1))
            if target is not None:
                item = resolve_source_fragment(target, name, visiting | {key}, budget)
                if item is not None:
                    found.append(item)
        unique = {repr(item): item for item in found}
        return next(iter(unique.values())) if len(unique) == 1 else None

    def imported_source_fragments(relative, source_text):
        """Resolve named local JS/TS imports through local barrel re-exports."""
        fragments = {}
        extensions = ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts',
                      '.vue', '.svelte', '.graphql', '.graphqls', '.gql')
        def resolve_import_target(reference):
            if not reference.startswith('.') or '\\' in reference:
                return None
            base = posixpath.normpath(posixpath.join(posixpath.dirname(relative), reference))
            if base == '..' or base.startswith('../'):
                return None
            options = [base] if Path(base).suffix else [base + ext for ext in extensions]
            options.extend(f'{base}/index{ext}' for ext in extensions)
            return next((item for item in options if item in source_texts), None)

        for match in _GRAPHQL_JS_IMPORT.finditer(source_text):
            module, reference = match.groups()
            target = resolve_import_target(reference)
            if target is None:
                continue
            for item in module.split(','):
                imported = re.fullmatch(r'\s*([A-Za-z_$][\w$]*)(?:\s+as\s+([A-Za-z_$][\w$]*))?\s*', item)
                if imported:
                    original, local = imported.group(1), imported.group(2) or imported.group(1)
                    definition = resolve_source_fragment(target, original)
                    if definition is not None:
                        fragments[local] = definition
        for match in _GRAPHQL_JS_DEFAULT_IMPORT.finditer(source_text):
            local, reference = match.groups()
            target = resolve_import_target(reference)
            if target is None:
                continue
            definition = resolve_source_fragment(target, 'default')
            if definition is None and Path(target).suffix.casefold() in _GRAPHQL_SUFFIXES:
                available = source_fragments.get(target, {})
                if len(available) == 1:
                    definition = next(iter(available.values()))
            if definition is not None:
                fragments[local] = definition
        return fragments

    def imported_fragments(relative, visiting=frozenset(), budget=None):
        budget = [0] if budget is None else budget
        fragments = {}
        text = graphql_sources.get(relative, "")
        for reference in _GRAPHQL_IMPORT.findall(text):
            if reference.startswith(("/", "\\")) or "\\" in reference:
                unresolved_imports.append({"file": relative, "reference": reference, "reason": "import must be repository-relative"})
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(relative), reference))
            if target == '..' or target.startswith('../'):
                unresolved_imports.append({"file": relative, "reference": reference, "reason": "import must stay inside the repository"})
                continue
            options = [target] if Path(target).suffix else [target + ext for ext in (".graphql", ".graphqls", ".gql")]
            target = next((item for item in options if item in source_set), None)
            if target is None:
                unresolved_imports.append({"file": relative, "reference": reference, "reason": "imported document is missing or excluded"})
                continue
            if target in visiting:
                unresolved_imports.append({"file": relative, "reference": reference, "reason": "cyclic fragment import"})
                continue
            budget[0] += 1
            if budget[0] > _MAX_GRAPHQL_IMPORTS:
                unresolved_imports.append({"file": relative, "reference": reference, "reason": "fragment import limit reached"})
                break
            fragments.update(imported_fragments(target, visiting | {target}, budget))
            fragments.update(_graphql_fragment_definitions(graphql_sources[target]))
        return fragments

    for path in source_files:
        suffix = path.suffix.casefold()
        rel = path.relative_to(repo).as_posix()
        try:
            if path.stat().st_size > _MAX_BYTES:
                if suffix in _GRAPHQL_SUFFIXES:
                    skipped.append({"file": rel, "reason": "file too large"})
                continue
            source = read_bytes_or_none(path)
        except OSError:
            source = None
        if source is None:
            if suffix in _GRAPHQL_SUFFIXES:
                skipped.append({"file": rel, "reason": "unreadable"})
            continue
        text = source.decode("utf-8", "replace")
        imported = dict(global_fragments)
        if suffix in _GRAPHQL_SUFFIXES:
            imported.update(imported_fragments(rel, frozenset({rel})))
        else:
            imported.update(imported_source_fragments(rel, text))
        for document, line_offset, source_kind in _graphql_documents(text, suffix):
            documents_seen += 1
            unresolved_spreads = []
            for operation, field, line in _graphql_fields(document, imported, unresolved_spreads):
                operations_seen += 1
                targets = by_field.get((operation, field), [])
                call = {"file": rel, "line": line + line_offset, "operation": operation, "field": field,
                        "source": source_kind, "evidence_type": "static", "confidence": "matched" if targets else "inferred"}
                calls.append(call)
                if not targets:
                    continue
                for endpoint in targets:
                    links.append({"call_file": rel, "call_line": line + line_offset,
                                  "operation": operation, "field": field,
                                  "contract_file": endpoint["file"], "contract_line": endpoint["line"],
                                  "contract_handler": endpoint.get("handler"),
                                  "evidence_type": "contract-candidate", "source": source_kind,
                                  "confidence": "matched" if len(targets) == 1 else "inferred",
                                  "ambiguous": len(targets) > 1,
                                  "note": "matching GraphQL root field is a static schema candidate; client execution, resolver binding and service identity are not verified"})
            for name in unresolved_spreads:
                reason = "ambiguous fragment name across repository" if name in ambiguous_fragments else "fragment definition is unavailable locally"
                unresolved_imports.append({"file": rel, "reference": name, "reason": reason})
                if operations_seen >= _MAX_LINKS:
                    truncated = True
                    break
            if truncated:
                break
        if truncated:
            break
    calls.sort(key=lambda row: (row["file"], row["line"], row["operation"], row["field"]))
    links.sort(key=lambda row: (row["call_file"], row["call_line"], row["contract_file"], row["contract_line"]))
    return {"graphql_calls": calls, "graphql_matches": links,
            "graphql_coverage": {"contract_operations": len(contracts), "documents_seen": documents_seen,
                                 "operations_seen": operations_seen, "truncated": truncated,
                                 "skipped_files": skipped,
                                 "unresolved_imports": unresolved_imports,
                                 "limitations": "Checked-in GraphQL documents resolve unique local fragment names and bounded repository-relative #import chains; duplicate names remain ambiguous. Static gql/graphql tags and operations are read; operation matches do not establish execution, resolver binding or service identity."}}
