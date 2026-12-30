Warning: truncated output (original token count: 49656)
Total output lines: 3788

"""Attach conservative package/symbol reachability evidence to SCA findings.

Go, RustSec, PyPI, and structured npm advisory records can name affected
symbols or imports. For those advisories, this module matches direct imported
calls and uses Aletheore's own call graph to check whether the caller is
reachable from a supported CLI entry point or mapped route. For npm and Cargo
advisories without function metadata, Maven, NuGet, Packagist, RubyGems, and
SwiftPM, it matches direct imported package calls and supported CLI entrypoints
against Aletheore's route and call graphs. Package-call reachability does not
establish use of an advisory-vulnerable symbol. Reachability never suppresses
the package advisory finding.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections import deque
from pathlib import Path, PurePosixPath

import tree_sitter_go
import tree_sitter_java
import tree_sitter_python
import tree_sitter_rust
from tree_sitter import Language, Node, Parser

from aletheore.call_edges.model import CallGraph
from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files
from aletheore.call_edges.kotlin import _parse_kotlin

_MAX_SOURCE_FILES = 20_000
_MAX_GRAPH_NODES = 100_000
_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
_JAVA_SOURCE_EXTENSIONS = {".java"}
_KOTLIN_SOURCE_EXTENSIONS = {".kt"}
_CSHARP_SOURCE_EXTENSIONS = {".cs"}
_PHP_SOURCE_EXTENSIONS = {".php"}


def _ecosystem(finding: dict) -> str:
    return str(finding.get("ecosystem") or "").casefold()


def _canonical_rust_symbol(value: str) -> str:
    """Normalize Rust crate spelling while keeping the full symbol path."""
    return value.replace(" ", "").replace("-", "_").removeprefix("::")


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _npm_package_for_specifier(specifier: str) -> str | None:
    """Normalize bare npm and Deno ``npm:`` imports to an npm package name."""
    specifier = specifier.strip("\"'")
    if specifier.startswith(("jsr:", "http://", "https://", "file:", "workspace:")):
        return None
    if specifier.startswith("npm:"):
        specifier = specifier.removeprefix("npm:")
        if specifier.startswith("@"):  # @scope/name@version/subpath
            parts = specifier.split("/")
            if len(parts) < 2:
                return None
            package = parts[1].split("@", 1)[0]
            return f"{parts[0]}/{package}" if package else None
        package = specifier.split("/", 1)[0].split("@", 1)[0]
        return package or None
    if not specifier or specifier.startswith((".", "/", "#")):
        return None
    return "/".join(specifier.split("/")[:2]) if specifier.startswith("@") else specifier.split("/")[0]


def _npm_cli_paths(repo_path: Path, skips: list[dict]) -> set[str]:
    """Return safe, repository-relative JavaScript paths declared as npm bins."""
    manifest_path = repo_path / "package.json"
    if manifest_path.is_symlink():
        skips.append({"path": "package.json", "reason": "npm manifest symlinks are not followed"})
        return set()
    if not manifest_path.is_file():
        return set()
    raw = read_bytes_or_none(manifest_path)
    if raw is None:
        skips.append({"path": "package.json", "reason": "npm manifest was unreadable"})
        return set()
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        skips.append({"path": "package.json", "reason": "npm manifest did not parse cleanly"})
        return set()
    if not isinstance(document, dict):
        return set()
    declared = document.get("bin")
    targets = [declared] if isinstance(declared, str) else (
        list(declared.values()) if isinstance(declared, dict) else []
    )
    paths: set[str] = set()
    for target in targets:
        if not isinstance(target, str) or "\\" in target:
            continue
        candidate = PurePosixPath(target)
        if candidate.is_absolute() or ".." in candidate.parts:
            continue
        normalized = candidate.as_posix().removeprefix("./")
        if normalized and normalized != ".":
            paths.add(normalized)
    return paths


def _js_imported_packages(
    repo_path: Path,
) -> tuple[list[dict], list[dict], set[str], set[tuple[str, str]]]:
    """Collect direct npm calls and exact top-level calls in declared CLI bins."""
    from .scanner import graph as graph_scanner

    calls: list[dict] = []
    skips: list[dict] = []
    uncertain_packages: set[str] = set()
    cli_paths = _npm_cli_paths(repo_path, skips)
    cli_entrypoints: set[tuple[str, str]] = set()
    deno_alias_cache: dict[Path, dict[str, str | None]] = {}

    def deno_aliases_for(source_path: Path) -> dict[str, str | None]:
        current = source_path.parent
        while current == repo_path or repo_path in current.parents:
            if current in deno_alias_cache:
                return deno_alias_cache[current]
            config_path = next(
                (current / name for name in ("deno.json", "deno.jsonc") if (current / name).is_file()),
                None,
            )
            if config_path is not None:
                from .scanner.js_resolve import _strip_jsonc

                try:
                    config = json.loads(_strip_jsonc(config_path.read_text(encoding="utf-8")))
                except (OSError, ValueError, RecursionError):
                    aliases: dict[str, str | None] = {}
                else:
                    imports = config.get("imports") if isinstance(config, dict) else None
                    aliases = {
                        key: _npm_package_for_specifier(value)
                        for key, value in imports.items()
                        if isinstance(key, str) and isinstance(value, str)
                    } if isinstance(imports, dict) else {}
                deno_alias_cache[current] = aliases
                return aliases
            if current == repo_path:
                break
            current = current.parent
        return {}

    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix not in _JS_EXTENSIONS:
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_SOURCE_FILES:
            skips.append({"reason": f"JavaScript/TypeScript source scan reached its {_MAX_SOURCE_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skips.append({"path": relative, "reason": "JavaScript/TypeScript source was unreadable"})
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
        imported_symbols: dict[str, str] = {}
        recognized_package_loader_calls: set[tuple[int, str]] = set()
        deno_aliases = deno_aliases_for(path)

        def resolved_package(specifier: str) -> str | None:
            if specifier in deno_aliases:
                return deno_aliases[specifier]
            for alias, package in deno_aliases.items():
                if alias.endswith("/") and specifier.startswith(alias):
                    return package
            return _npm_package_for_specifier(specifier)

        def add_import(specifier_node: Node | None, locals_by_package: list[tuple[str, str | None]]) -> None:
            if specifier_node is None:
                return
            specifier = _text(source, specifier_node).strip("\\\"'")
            package = resolved_package(specifier)
            if package is None:
                return
            for local, symbol in locals_by_package:
                if local:
                    bindings[local] = package
                    if symbol:
                        imported_symbols[local] = symbol
                    else:
                        imported_symbols.pop(local, None)

        def package_for_specifier(specifier_node: Node | None) -> str | None:
            if specifier_node is None:
                return None
            specifier = _text(source, specifier_node).strip("\\\"'")
            return resolved_package(specifier)

        for top in tree.root_node.named_children:
            if top.type == "import_statement":
                clause = next((child for child in top.named_children if child.type == "import_clause"), None)
                locals_by_package: list[tuple[str, str | None]] = []
                if clause is not None:
                    for child in clause.named_children:
                        if child.type == "identifier":
                            locals_by_package.append((_text(source, child), None))
                        elif child.type == "namespace_import":
                            locals_by_package.extend(
                                (_text(source, item), None) for item in child.named_children if item.type == "identifier"
                            )
                        elif child.type == "named_imports":
                            for item in child.named_children:
                                if item.type != "import_specifier":
                                    continue
                                original = item.child_by_field_name("name")
                                alias = item.child_by_field_name("alias") or original
                                if original is not None and alias is not None:
                                    locals_by_package.append((_text(source, alias), _text(source, original)))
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
                    package = package_for_specifier(args.named_children[0])
                    if package is not None and name.type in {"identifier", "object_pattern"}:
                        recognized_package_loader_calls.add((value.start_byte, package))
                    if name.type == "identifier":
                        add_import(args.named_children[0], [(_text(source, name), None)])
                    elif name.type == "object_pattern":
                        locals_by_package: list[tuple[str, str | None]] = []
                        for item in name.named_children:
                            if item.type == "shorthand_property_identifier_pattern":
                                symbol = _text(source, item)
                                locals_by_package.append((symbol, symbol))
                            elif item.type == "pair_pattern":
                                value_node = item.child_by_field_name("value")
                                key_node = item.child_by_field_name("key")
                                if value_node is not None and value_node.type == "identifier" and key_node is not None:
                                    locals_by_package.append((_text(source, value_node), _text(source, key_node)))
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

        shadowed_cache: dict[tuple[int, str], bool] = {}

        def shadowed_in_function(local: str, function: Node) -> bool:
            cache_key = (function.start_byte, local)
            if cache_key in shadowed_cache:
                return shadowed_cache[cache_key]
            params = function.child_by_field_name("parameters")
            work = [params] if params is not None else []
            while work:
                item = work.pop()
                if item.type == "identifier" and _text(source, item) == local:
                    shadowed_cache[cache_key] = True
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
                        shadowed_cache[cache_key] = True
                        return True
                work.extend(item.named_children)
            shadowed_cache[cache_key] = False
            return False

        function_dynamic_bindings: dict[tuple[int, str], tuple[str, int] | None] = {}
        function_dynamic_symbols: dict[tuple[int, str], str] = {}
        for item in _walk_nodes(tree.root_node):
            if item.type != "variable_declarator":
                continue
            name = item.child_by_field_name("name")
            value = item.child_by_field_name("value")
            if name is None or value is None or value.type != "await_expression":
                continue
            imported = next((child for child in value.named_children if child.type == "call_expression"), None)
            if imported is None:
                continue
            function_node = imported.child_by_field_name("function")
            arguments = imported.child_by_field_name("arguments")
            if (
                function_node is None or _text(source, function_node) != "import"
                or arguments is None or not arguments.named_children
            ):
                continue
            package = package_for_specifier(arguments.named_children[0])
            context = enclosing_function(item)
            if package is None:
                continue
            if name.type in {"identifier", "object_pattern"}:
                recognized_package_loader_calls.add((imported.start_byte, package))
            scope_start = context[1].start_byte if context is not None else -1
            local_names: list[tuple[Node, str | None]] = []
            if name.type == "identifier":
                local_names.append((name, None))
            elif name.type == "object_pattern":
                for property_node in name.named_children:
                    if property_node.type == "shorthand_property_identifier_pattern":
                        symbol = _text(source, property_node)
                        local_names.append((property_node, symbol))
                    elif property_node.type == "pair_pattern":
                        local = property_node.child_by_field_name("value")
                        exported = property_node.child_by_field_name("key")
                        if local is not None and local.type == "identifier" and exported is not None:
                            local_names.append((local, _text(source, exported)))
            for local_node, symbol in local_names:
                local = _text(source, local_node)
                key = (scope_start, local)
                if key in function_dynamic_bindings:
                    function_dynamic_bindings[key] = None
                    function_dynamic_symbols.pop(key, None)
                else:
                    function_dynamic_bindings[key] = (package, local_node.start_byte)
                    if symbol:
                        function_dynamic_symbols[key] = symbol

        dynamic_binding_package_cache: dict[tuple[int, str, int], str | None] = {}
        dynamic_reassigned_names: set[str] | None = None
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type in {"call_expression", "new_expression"}:
                function = node.child_by_field_name("function") or node.child_by_field_name("constructor")
                if function is not None:
                    local = _text(source, function)
                    imported_member = None
                    args = node.child_by_field_name("arguments")
                    if local in {"import", "require"} and args is not None and args.named_children:
                        unresolved_package = package_for_specifier(args.named_children[0])
                        if unresolved_package and (node.start_byte, unresolved_package) not in recognized_package_loader_calls:
                            uncertain_packages.add(unresolved_package)
                    if "." in local:
                        root_local, imported_member = local.split(".", 1)
                        local = root_local.strip("() ")
                    package = bindings.get(local)
                    context = enclosing_function(node)
                    scope_start = context[1].start_byte if context is not None else -1
                    dynamic_binding = function_dynamic_bindings.get((scope_start, local))
                    dynamic_binding_scope = scope_start
                    if dynamic_binding is None and context is not None:
                        dynamic_binding = function_dynamic_bindings.get((-1, local))
                        dynamic_binding_scope = -1
                    imported_symbol = imported_symbols.get(local) or imported_member
                    if dynamic_binding is not None:
                        imported_symbol = function_dynamic_symbols.get((dynamic_binding_scope, local)) or imported_member
                        cache_key = (scope_start, local, dynamic_binding_scope)
                        if cache_key in dynamic_binding_package_cache:
                            package = dynamic_binding_package_cache[cache_key]
                        else:
                            package, declaration_start = dynamic_binding
                            if dynamic_binding_scope == -1:
                                # Top-level bindings are used only for declared CLI
                                # roots below or function calls that close over the
                                # module binding. Any reassignment makes their package
                                # identity uncertain. Build this set once instead of
                                # walking the whole tree for every call site.
                                if dynamic_reassigned_names is None:
                                    dynamic_reassigned_names = set()
                                    for other in _walk_nodes(tree.root_node):
                                        if other.type not in {
                                            "assignment_expression", "assignment", "assignment_statement",
                                            "augmented_assignment", "operator_assignment",
                                        }:
                                            continue
                                        left = other.child_by_field_name("left") or other.child_by_field_name("target")
                                        if left is not None and left.type == "identifier":
                                            dynamic_reassigned_names.add(_text(source, left))
                                if local in dynamic_reassigned_names:
                                    package = None
                                if context is not None and shadowed_in_function(local, context[1]):
                                    package = None
                            elif context is not None:
                                # The declaration that establishes this binding is
                                # expected; another same-named local or parameter makes
                                # the package identity ambiguous.
                                params = context[1].child_by_field_name("parameters")
                                if params is not None and any(
                                    part.type == "identifier" and _text(source, part) == local
                                    for part in _walk_nodes(params)
                                ):
                                    package = None
                                else:
                                    for other in _walk_nodes(context[1]):
                                        if other.type == "variable_declarator":
                                            other_name = other.child_by_field_name("name")
                                            same_name_declaration = (
                                                other_name is not None and other_name.type == "identifier"
                                                and _text(source, other_name) == local
                                                and other_name.start_byte != declaration_start
                                            )
                                        elif other.type in {
                                            "assignment_expression", "assignment", "assignment_statement",
                                            "augmented_assignment", "operator_assignment",
                                        }:
                                            left = other.child_by_field_name("left") or other.child_by_field_name("target")
                                            same_name_declaration = (
                                                left is not None and left.type == "identifier"
                                                and _text(source, left) == local
                                            )
                                        else:
                                            same_name_declaration = False
                                        if same_name_declaration:
                                            package = None
                                            break
                            dynamic_binding_package_cache[cache_key] = package
                    dynamic_binding_valid = dynamic_binding is not None and package is not None
                    if package and context and (
                        dynamic_binding_valid or not shadowed_in_function(local, context[1])
                    ):
                        call = {"file": relative, "caller": context[0], "line": node.start_point[0] + 1, "package": package}
                        if imported_symbol:
                            call["symbol"] = imported_symbol
                        calls.append(call)
                    elif package and context is None and relative in cli_paths:
                        # A direct package call at module scope in a manifest-declared
                        # executable is an actual CLI root; ordinary module top-level
                        # calls are not promoted merely because their package is used.
                        caller = "<module>"
                        call = {"file": relative, "caller": caller, "line": node.start_point[0] + 1, "package": package}
                        if imported_symbol:
                            call["symbol"] = imported_symbol
                        calls.append(call)
                        cli_entrypoints.add((relative, caller))
            elif node.type == "identifier":
                local_name = _text(source, node)
                bound_package = bindings.get(local_name)
                context = enclosing_function(node)
                scope_start = context[1].start_byte if context is not None else -1
                dynamic_binding = function_dynamic_bindings.get((scope_start, local_name))
                if dynamic_binding is None and context is not None:
                    dynamic_binding = function_dynamic_bindings.get((-1, local_name))
                if dynamic_binding is not None:
                    bound_package = dynamic_binding[0]
                if bound_package is None:
                    continue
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
                direct_call = False
                parent = node.parent
                if parent is not None and parent.type in {"call_expression", "new_expression"}:
                    target = parent.child_by_field_name("function") or parent.child_by_field_name("constructor")
                    direct_call = target is not None and target.id == node.id
                elif parent is not None and parent.type == "member_expression":
                    grandparent = parent.parent
                    if grandparent is not None and grandparent.type in {"call_expression", "new_expression"}:
                        target = grandparent.child_by_field_name("function") or grandparent.child_by_field_name("constructor")
                        direct_call = target is not None and target.id == parent.id
                if not declaration and not direct_call:
                    uncertain_packages.add(bound_package)
            stack.extend(reversed(node.named_children))
    return calls, skips, uncertain_packages, cli_entrypoints


def _reachable_import_callers(
    graph: CallGraph | None,
    calls: list[dict],
    endpoints: list[dict],
    languages: set[str],
    label: str,
    callee_names: dict[tuple[str, int], str] | None = None,
    cli_entrypoints: set[tuple[str, str]] | None = None,
) -> tuple[set[tuple[str, str]], str | None]:
    if graph is None:
        return set(), "Aletheore call graph is unavailable"
    if set(getattr(graph, "failed_languages", ())) & languages:
        return set(), f"Aletheore {label} call-graph extraction failed"
    known = {(call["file"], call["caller"]) for call in calls}
    adjacency: dict[tuple[str, str], set[tuple[str, str]]] = {}
    graph_nodes: set[tuple[str, str]] = set(known)
    for edge in graph.edges:
        if edge.confidence not in {"resolved", "exact"}:
            continue
        source = (edge.caller_file, edge.caller)
        target = callee_names.get((edge.callee_file, edge.callee_line), edge.callee) if callee_names else edge.callee
        target = (edge.callee_file, target)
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
        matches = {
            node for node in graph_nodes
            if node[0] == file_path and re.split(r"[.:]", node[1])[-1] == terminal
        }
        if len(matches) == 1:
            roots.update(matches)
    for file_path, function_name in cli_entrypoints or ():
        matches = {
            node for node in graph_nodes
            if node[0] == file_path and (
                node[1] == function_name
                or (
                    ("." in function_name or "::" in function_name)
                    and (node[1].endswith("." + function_name) or node[1].endswith("::" + function_name))
                )
                or (
                    "." not in function_name and "::" not in function_name
                    and re.split(r"[.:]", node[1])[-1] == function_name
                )
            )
        }
        if len(matches) == 1:
            roots.update(matches)
    if not roots:
        return set(), "No uniquely mapped route handler or CLI entry point was found as a graph root"
    reached = set(roots)
    pending = deque(roots)
    while pending and len(reached) <= _MAX_GRAPH_NODES:
        current = pending.popleft()
        for target in adjacency.get(current, ()):
            if target not in reached:
                reached.add(target)
                pending.append(target)
    if pending:
        return set(), f"{label} SCA reachability exceeded its {_MAX_GRAPH_NODES}-node limit"
    return reached, None


_VCPKG_C_CPP_APIS: dict[str, tuple[re.Pattern[str], re.Pattern[str]]] = {
    # Keep this registry deliberately small: each entry requires both the
    # package's canonical public header and a package-specific API prefix.
    "fmt": (re.compile(r"fmt/.+\.h(?:pp)?$"), re.compile(r"^(?:::)?fmt::[A-Za-z_]")),
    "zlib": (re.compile(r"(?:^|/)zlib\.h$"), re.compile(r"^(?:::)?(?:deflate|inflate|compress|uncompress|gz[A-Za-z0-9_]*|crc32|adler32|zlibVersion|zError)\s*$")),
    "libcurl": (re.compile(r"curl/curl\.h$"), re.compile(r"^(?:::)?curl_(?:easy|multi|share|global|version)[A-Za-z0-9_]*\s*$")),
    "openssl": (re.compile(r"openssl/.+\.h$"), re.compile(r"^(?:::)?(?:SSL|EVP|X509|BIO|PEM|RAND|PKCS|OPENSSL)_[A-Za-z0-9_]*\s*$")),
    "libxml2": (re.compile(r"libxml/.+\.h$"), re.compile(r"^(?:::)?(?:xml|html)[A-Z_a-z][A-Za-z0-9_]*\s*$")),
    "sqlite3": (re.compile(r"sqlite3\.h$"), re.compile(r"^(?:::)?sqlite3_[A-Za-z0-9_]*\s*$")),
    "c-ares": (re.compile(r"ares\.h$"), re.compile(r"^(?:::)?ares_[A-Za-z0-9_]*\s*$")),
    "libssh2": (re.compile(r"libssh2\.h$"), re.compile(r"^(?:::)?libssh2_[A-Za-z0-9_]*\s*$")),
    "libpng": (re.compile(r"png\.h$"), re.compile(r"^(?:::)?png_[A-Za-z0-9_]*\s*$")),
    "libarchive": (re.compile(r"archive\.h$"), re.compile(r"^(?:::)?archive_[A-Za-z0-9_]*\s*$")),
}


def _vcpkg_imported_packages(
    repo_path: Path, package_names: set[str]
) -> tuple[list[dict], list[dict], set[str], set[str], set[tuple[str, str]]]:
    """Collect direct calls through a small set of canonical vcpkg C/C++ APIs.

    C/C++ package names rarely identify namespaces. A package is therefore
    recognized only when its exact vcpkg port name has an explicit public
    header/API pair below; other ports remain unknown rather than being
    guessed from an include basename.
    """
    from .scanner.graph import C_LANGUAGE, CPP_LANGUAGE
    from .static_analysis.graph_taint_c_cpp import _function_name

    package_by_key = {
        name.casefold(): name for name in package_names
        if isinstance(name, str) and name.casefold() in _VCPKG_C_CPP_APIS
    }
    recognized = set(package_by_key.values())
    calls: list[dict] = []
    skips: list[dict] = []
    uncertain: set[str] = set()
    cli_entrypoints: set[tuple[str, str]] = set()
    extensions = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx"}
    parsers = {"c": Parser(C_LANGUAGE), "cpp": Parser(CPP_LANGUAGE)}
    include_pattern = re.compile(rb"(?m)^\s*#\s*include\s*[<\"]([^>\"]+)[>\"]")
    source_count = 0

    for path in _iter_source_files(repo_path):
        if path.suffix.casefold() not in extensions:
            continue
        source_count += 1
        relative = path.relative_to(repo_path).as_posix()
        if source_count > _MAX_SOURCE_FILES:
            skips.append({"reason": f"C/C++ package-use scan reached its {_MAX_SOURCE_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skips.append({"path": relative, "reason": "C/C++ source was unreadable"})
            continue
        parser = parsers["c" if path.suffix.casefold() in {".c", ".h"} else "cpp"]
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skips.append({"path": relative, "reason": "C/C++ source did not parse cleanly"})
            continue
        headers = [match.group(1).decode("utf-8", errors="replace") for match in include_pattern.finditer(source)]
        if not headers:
            continue
        for node in _walk_nodes(tree.root_node):
            if node.type != "function_definition":
                continue
            caller = _function_name(node, source)
            if caller == "main":
                cli_entrypoints.add((relative, caller))
            body = node.child_by_field_name("body")
            if body is None:
                continue
            package_headers = {
                key for key in package_by_key
                if any(_VCPKG_C_CPP_APIS[key][0].search(header) for header in headers)
            }
            direct_callee_ranges: dict[str, set[tuple[int, int]]] = {
                key: set() for key in package_headers
            }
            for call in _walk_nodes(body):
                if call.type != "call_expression":
                    continue
                function = call.child_by_field_name("function")
                if function is None:
                    continue
                callee = _text(source, function)
                for key in package_headers:
                    package = package_by_key[key]
                    _header_pattern, api_pattern = _VCPKG_C_CPP_APIS[key]
                    if api_pattern.search(callee):
                        direct_callee_ranges[key].add((function.start_byte, function.end_byte))
                        calls.append({
                            "package": package,
                            "file": relative,
                            "caller": caller,
                            "line": call.start_point[0] + 1,
                        })
            for reference in _walk_nodes(body):
                if reference.type not in {
                    "identifier", "field_identifier", "namespace_identifier", "qualified_identifier",
                }:
                    continue
                for key in package_headers:
                    _header_pattern, api_pattern = _VCPKG_C_CPP_APIS[key]
                    if (
                        api_pattern.search(_text(source, reference))
                        and not any(
                            start <= reference.start_byte and reference.end_byte <= end
                            for start, end in direct_callee_ranges[key]
                        )
                    ):
                        uncertain.add(package_by_key[key])
    return calls, skips, uncertain, recognized, cli_entrypoints


def _rust_imported_packages(
    repo_path: Path, package_names: set[str]
) -> tuple[list[dict], list[dict], set[str], set[tuple[str, str]]]:
    """Collect direct Cargo calls and exact binary-target ``main`` roots."""
    parser = Parser(Language(tree_sitter_rust.language()))
    calls: list[dict] = []
    skips: list[dict] = []
    uncertain_packages: set[str] = set()
    cli_entrypoints: set[tuple[str, str]] = set()
    cli_target_paths: set[str] = set()
    crate_to_package: dict[str, str] = {}

    manifest_path = repo_path / "Cargo.toml"
    if manifest_path.is_symlink():
        skips.append({"path": "Cargo.toml", "reason": "Cargo root manifest symlinks are not followed"})
    elif manifest_path.is_file():
        manifest = read_bytes_or_none(manifest_path)
        if manifest is None:
            skips.append({"path": "Cargo.toml", "reason": "Cargo manifest was unreadable"})
        else:
            try:
                root_document = tomllib.loads(manifest.decode("utf-8"))
            except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
                skips.append({"path": "Cargo.toml", "reason": "Cargo manifest did not parse cleanly"})
            else:
                documents = [("Cargo.toml", root_document)]
                workspace = root_document.get("workspace")
                members = workspace.get("members", []) if isinstance(workspace, dict) else []
                if isinstance(members, list):
                    manifest_paths: set[Path] = set()
                    for member in members:
                        if not isinstance(member, str):
                            continue
                        member_path = Path(member)
                        if member_path.is_absolute() or ".." in member_path.parts:
                            skips.append({"path": member, "reason": "Cargo workspace member path escaped the repository"})
                            continue
                        try:
                            candidates = repo_path.glob(f"{member.rstrip('/')}/Cargo.toml")
                            for candidate in candidates:
                                if len(manifest_paths) >= 2_000:
                                    if not any("2,000-file limit" in str(skip.get("reason")) for skip in skips):
                                        skips.append({"reason": "Cargo workspace manifest scan reached its 2,000-file limit"})
                                    break
                                if (
                                    not candidate.is_symlink()
                                    and candidate.resolve().is_relative_to(repo_path.resolve())
                                    and candidate.is_file()
                                ):
                                    manifest_paths.add(candidate)
                        except (OSError, ValueError):
                            skips.append({"path": member, "reason": "Cargo workspace member path could not be resolved"})
                    for candidate in sorted(manifest_paths):
                        rel = candidate.relative_to(repo_path).as_posix()
                        raw = read_bytes_or_none(candidate)
                        if raw is None:
                            skips.append({"path": rel, "reason": "Cargo workspace manifest was unreadable"})
                            continue
                        try:
                            documents.append((rel, tomllib.loads(raw.decode("utf-8"))))
                        except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
                            skips.append({"path": rel, "reason": "Cargo workspace manifest did not parse cleanly"})
                for rel, document in documents:
                    package_data = document.get("package")
                    package_dir = Path(rel).parent
                    if isinstance(package_data, dict):
                        def add_target(target: str, manifest_label: str) -> None:
                            target_path = Path(target)
                            if target_path.is_absolute() or ".." in target_path.parts:
                                skips.append({
                                    "path": f"{manifest_label}:{target}",
                                    "reason": "Cargo binary target path escaped its package directory",
                                })
                                return
                            candidate = repo_path / package_dir / target_path
                            try:
                                if (
                                    not candidate.is_symlink()
                                    and candidate.resolve().is_relative_to(repo_path.resolve())
                                    and candidate.is_file()
                                ):
                                    cli_target_paths.add(candidate.relative_to(repo_path).as_posix())
                            except (OSError, ValueError):
                                skips.append({
                                    "path": f"{manifest_label}:{target}",
                                    "reason": "Cargo binary target path could not be resolved",
                                })

                        raw_bins = document.get("bin", [])
                        if isinstance(raw_bins, list):
                            for target in raw_bins:
                                if not isinstance(target, dict):
                                    continue
                                path_value = target.get("path")
                                if isinstance(path_value, str):
                                    add_target(path_value, rel)
                                elif isinstance(target.get("name"), str):
                                    name = target["name"]
                                    add_target(f"src/bin/{name}.rs", rel)
                                    add_target(f"src/bin/{name}/main.rs", rel)
                        if package_data.get("autobins", True) is not False:
                            for default_path in ("src/main.rs", "src/bin/*.rs", "src/bin/*/main.rs"):
                                try:
                                    for candidate in (repo_path / package_dir).glob(default_path):
                                        if len(cli_target_paths) >= 2_000:
                                            skips.append({
                                                "path": rel,
                                                "reason": "Cargo binary target scan reached its 2,000-file limit",
                                            })
                                            break
                                        if not candidate.is_symlink() and candidate.is_file():
                                            try:
                                                if candidate.resolve().is_relative_to(repo_path.resolve()):
                                                    cli_target_paths.add(candidate.relative_to(repo_path).as_posix())
                                            except (OSError, ValueError):
                                                continue
                                except OSError:
                                    skips.append({"path": rel, "reason": "Cargo binary targets could not be listed"})
                    dependency_tables = [document.get(key, {}) for key in (
                        "dependencies", "dev-dependencies", "build-dependencies",
                    )]
                    local_workspace = document.get("workspace")
                    if isinstance(local_workspace, dict):
                        dependency_tables.append(local_workspace.get("dependencies", {}))
                    targets = document.get("target")
                    if isinstance(targets, dict):
                        dependency_tables.extend(
                            value.get(key, {})
                            for value in targets.values() if isinstance(value, dict)
                            for key in ("dependencies", "dev-dependencies", "build-dependencies")
                        )
                    for table in dependency_tables:
                        if not isinstance(table, dict):
                            continue
                        for alias, value in table.items():
                            actual = value.get("package") if isinstance(value, dict) else alias
                            if isinstance(actual, str) and actual in package_names:
                                crate_to_package[alias.replace("-", "_")] = actual
    else:
        skips.append({"path": "Cargo.toml", "reason": "Cargo root manifest was not found"})

    files_seen = 0
    for path in _iter_source_files(repo_path):
        if path.suffix != ".rs":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_SOURCE_FILES:
            skips.append({"reason": f"Rust source scan reached its {_MAX_SOURCE_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skips.append({"path": relative, "reason": "Rust source was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skips.append({"path": relative, "reason": "Rust source did not parse cleanly"})
            continue

        if relative in cli_target_paths and any(
            item.type == "function_item"
            and (name := item.child_by_field_name("name")) is not None
            and _text(source, name) == "main"
            for item in tree.root_node.named_children
        ):
            cli_entrypoints.add((relative, "main"))

        bindings: dict[str, str] = {}
        binding_symbols: dict[str, str] = {}

        def canonical_symbol(raw: str, package: str, root: str | None = None) -> str | None:
            parts = raw.replace(" ", "").split("::")
            if not parts or not all(parts):
                return None
            expected_root = root or parts[0]
            if parts[0] != expected_root:
                return None
            crate = package.replace("-", "_")
            return "::".join([crate, *parts[1:]])

        def bind_use(
            node: Node,
            inherited_root: str | None = None,
            inherited_prefix: str | None = None,
        ) -> None:
            if node.type == "scoped_use_list":
                base = node.child_by_field_name("path")
                base_text = _text(source, base).replace(" ", "") if base is not None else ""
                root = base_text.split("::", 1)[0] if base_text else inherited_root
                package = crate_to_package.get(root or "")
                prefix = canonical_symbol(base_text, package, root) if package else inherited_prefix
                listing = node.child_by_field_name("list")
                if listing is not None:
                    for child in listing.named_children:
                        bind_use(child, root, prefix)
                return
            if node.type == "use_as_clause":
                alias = node.child_by_field_name("alias")
                target = node.child_by_field_name("path")
                root = inherited_root
                if root is None and target is not None:
                    root = _text(source, target).split("::", 1)[0]
                if alias is not None and root:
                    package = crate_to_package.get(root)
                    if package:
                        local = _text(source, alias)
                        bindings[local] = package
                        target_text = _text(source, target).replace(" ", "") if target is not None else ""
                        symbol = (
                            canonical_symbol(target_text, package, root)
                            if target_text.split("::", 1)[0] == root
                            else f"{inherited_prefix}::{target_text}" if inherited_prefix and target_text
                            else None
                        )
                        if symbol:
                            binding_symbols[local] = symbol
                return
            if node.type == "use_list":
                for child in node.named_children:
                    bind_use(child, inherited_root, inherited_prefix)
                return
            if node.type == "scoped_identifier":
                raw = _text(source, node).replace(" ", "")
                root = inherited_root or raw.split("::", 1)[0]
                leaf = node.child_by_field_name("name")
                package = crate_to_package.get(root)
                if package and leaf is not None:
                    local = _text(source, leaf)
                    bindings[local] = package
                    symbol = (
                        canonical_symbol(raw, package, root)
                        if raw.split("::", 1)[0] == root
                        else f"{inherited_prefix}::{raw}" if inherited_prefix
                        else None
                    )
                    if symbol:
                        binding_symbols[local] = symbol
                return
            if node.type == "identifier":
                root = inherited_root or _text(source, node)
                package = crate_to_package.get(root)
                if package:
                    local = _text(source, node)
                    bindings[local] = package
                    if inherited_prefix:
                        binding_symbols[local] = f"{inherited_prefix}::{local}"
                    else:
                        binding_symbols[local] = package.replace("-", "_")
            for child in node.named_children:
                bind_use(child, inherited_root, inherited_prefix)

        for top in tree.root_node.named_children:
            if top.type == "use_declaration":
                argument = top.child_by_field_name("argument")
                if argument is not None:
                    bind_use(argument)
            elif top.type == "extern_crate_declaration":
                name = top.child_by_field_name("name")
                alias = top.child_by_field_name("alias") or name
                if alias is not None:
                    package = crate_to_package.get(_text(source, name)) if name is not None else None
                    if package:
                        bindings[_text(source, alias)] = package

        def enclosing_function(node: Node) -> tuple[str, Node] | None:
            current = node.parent
            while current is not None:
                if current.type == "function_item":
                    name = current.child_by_field_name("name")
                    if name is None:
                        return None
                    function_name = _text(source, name)
                    impl_item = current.parent.parent if current.parent is not None and current.parent.parent is not None else None
                    if impl_item is not None and impl_item.type == "impl_item":
                        owner = impl_item.child_by_field_name("type")
                        if owner is not None:
                            function_name = f"{_text(source, owner)}::{function_name}"
                    return function_name, current
                current = current.parent
            return None

        def shadowed(local: str, function: Node) -> bool:
            parameters = function.child_by_field_name("parameters")
            stack = [parameters] if parameters is not None else []
            while stack:
                item = stack.pop()
                if item.type == "identifier" and _text(source, item) == local:
                    return True
                stack.extend(item.named_children)
            body = function.child_by_field_name("body")
            stack = [body] if body is not None else []
            while stack:
                item = stack.pop()
                if item.type == "function_item":
                    continue
                if item.type == "let_declaration":
                    pattern = item.child_by_field_name("pattern")
                    if pattern is not None and any(
                        child.type == "identifier" and _text(source, child) == local
                        for child in _walk_nodes(pattern)
                    ):
                        return True
                stack.extend(item.named_children)
            return False

        def is_direct_callee(node: Node) -> bool:
            current = node
            while current.parent is not None:
                parent = current.parent
                if parent.type == "call_expression":
                    function = parent.child_by_field_name("function")
                    return bool(
                        function is not None
                        and function.start_byte <= node.start_byte
                        and node.end_byte <= function.end_byte
                    )
                if parent.type in {"function_item", "block", "expression_statement", "let_declaration"}:
                    return False
                current = parent
            return False

        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type == "call_expression":
                function = node.child_by_field_name("function")
                if function is not None:
                    expression = _text(source, function)
                    root = re.split(r"::|\.", expression, maxsplit=1)[0]
                    package = crate_to_package.get(root) or bindings.get(root)
                    if package:
                        context = enclosing_function(node)
                        if context and not shadowed(root, context[1]):
                            suffix = expression[len(root):].removeprefix("::")
                            imported_base = binding_symbols.get(root)
                            symbol = (
                                f"{imported_base}::{suffix}" if imported_base and suffix
                                else imported_base if imported_base
                                else canonical_symbol(expression, package, root)
                            )
                            calls.append({
                                "file": relative, "caller": context[0], "line": node.start_point[0] + 1,
                                "package": package, **({"symbol": symbol} if symbol else {}),
                            })
            elif node.type == "identifier" and _text(source, node) in bindings:
                current = node.parent
                under_use = False
                while current is not None:
                    if current.type in {"use_declaration", "extern_crate_declaration"}:
                        under_use = True
                        break
                    current = current.parent
                if not under_use and not is_direct_callee(node):
                    uncertain_packages.add(bindings[_text(source, node)])
            elif node.type == "scoped_identifier":
                current = node.parent
                under_use = False
                while current is not None:
                    if current.type in {"use_declaration", "extern_crate_declaration"}:
                        under_use = True
                        break
                    current = current.parent
                root = _text(source, node).split("::", 1)[0]
                if not under_use and not is_direct_callee(node) and root in crate_to_package:
                    uncertain_packages.add(crate_to_package[root])
            stack.extend(reversed(node.named_children))
    return calls, skips, uncertain_packages, cli_entrypoints


def _python_cli_roots(root: Node, source: bytes, relative: str) -> set[tuple[str, str]]:
    """Return module functions called under an exact Python ``__main__`` guard."""
    guard_pattern = re.compile(
        r"\s*(?:__name__\s*==\s*['\"]__main__['\"]|['\"]__main__['\"]\s*==\s*__name__)\s*"
    )
    roots: set[tuple[str, str]] = set()
    for statement in root.named_children:
        if statement.type != "if_statement":
            continue
        condition = statement.child_by_field_name("condition")
        consequence = statement.child_by_field_name("consequence")
        if condition is None or consequence is None or not guard_pattern.fullmatch(_text(source, condition)):
            continue
        pending = [consequence]
        while pending:
            item = pending.pop()
            if item.type in {"function_definition", "async_function_definition", "class_definition", "lambda"}:
                continue
            if item.type == "call":
                function = item.child_by_field_name("function")
                if function is not None and function.type == "identifier":
                    roots.add((relative, _text(source, function)))
            pending.extend(reversed(item.named_children))
    return roots


def _python_imported_packages(
    repo_path: Path, package_names: set[str]
) -> tuple[list[dict], list[dict], set[str], set[str], set[tuple[str, str]]]:
    """Collect direct PyPI package calls only where dist and import roots normalize exactly."""
    from .call_edges.python import _own_names

    parser = Parser(Language(tree_sitter_python.language()))
    package_by_root = {
        re.sub(r"[-_.]+", "-", package).casefold(): package
        for package in package_names if isinstance(package, str)
    }
    calls: list[dict] = []
    skips: list[dict] = []
    uncertain_packages: set[str] = set()
    recognized_packages: set[str] = set()
    cli_entrypoints: set[tuple[str, str]] = set()
    # This iterator is one-shot; the local-module inventory and parse pass both
    # need to see the same repository files.
    source_paths = list(_iter_source_files(repo_path))
    local_modules: set[str] = set()
    for source_path in source_paths:
        if source_path.suffix != ".py":
            continue
        parts = source_path.relative_to(repo_path).parts
        if len(parts) == 1:
            local_modules.add(source_path.stem)
        elif parts[0] == "src" and len(parts) >= 2:
            local_modules.add(parts[1])
        else:
            local_modules.add(parts[0])
    files_seen = 0
    for path in source_paths:
        if path.suffix != ".py":
            continue
        files_seen += 1
        relative = path.relative_to(repo_path).as_posix()
        if files_seen > _MAX_SOURCE_FILES:
            skips.append({"reason": f"Python source scan reached its {_MAX_SOURCE_FILES}-file limit"})
            break
        source = read_bytes_or_none(path)
        if source is None:
            skips.append({"path": relative, "reason": "Python source was unreadable"})
            continue
        tree = parser.parse(source)
        if tree.root_node.has_error:
            skips.append({"path": relative, "reason": "Python source did not parse cleanly"})
            continue
        cli_entrypoints.update(_python_cli_roots(tree.root_node, source, relative))

        bindings: dict[str, str] = {}
        module_bindings: dict[str, str] = {}
        local_names_by_function: dict[int, set[str]] = {}

        def module_root(node: Node | None) -> str | None:
            if node is None or node.type == "relative_import":
                return None
            text = _text(source, n…19656 tokens truncated…   break
        raw = read_bytes_or_none(path)
        if raw is None:
            skips.append({"path": relative, "reason": "Swift source was unreadable"})
            continue
        tree = parser.parse(raw)
        if tree.root_node.has_error:
            skips.append({"path": relative, "reason": "Swift source did not parse cleanly"})
            continue

        executable_target = target_for_source(relative)
        if executable_target is not None:
            if path.name == "main.swift":
                cli_candidates.setdefault(executable_target, []).append((relative, "<module>"))
            for declaration in _walk_nodes(tree.root_node):
                if declaration.type != "function_declaration":
                    continue
                main_name = swift_main_owner(declaration, raw)
                if main_name is not None:
                    cli_candidates.setdefault(executable_target, []).append((relative, main_name))

        bindings: dict[str, str] = {}
        bound_packages: set[str] = set()
        for declaration in tree.root_node.named_children:
            if declaration.type != "import_declaration":
                continue
            imports = declaration.named_children
            if len(imports) != 1 or imports[0].type not in {"identifier", "simple_identifier"}:
                continue
            module = _text(raw, imports[0])
            owners = modules.get(module.casefold(), set())
            if len(owners) == 1:
                package = next(iter(owners))
                bindings[module.casefold()] = package
                bound_packages.add(package)
            elif owners:
                uncertain_packages.update(owners)

        handled_roots: set[int] = set()
        for node in _walk_nodes(tree.root_node):
            if node.type != "call_expression" or not node.named_children:
                continue
            callee = node.named_children[0]
            if callee.type != "navigation_expression" or not callee.named_children:
                continue
            root = callee.named_children[0]
            module = _text(raw, root)
            package = bindings.get(module.casefold())
            if package is None:
                continue
            caller = enclosing_function(node, raw)
            if caller is None:
                if executable_target is not None and path.name == "main.swift":
                    caller = "<module>"
                else:
                    uncertain_packages.add(package)
                    continue
            calls.append({"file": relative, "caller": caller, "line": node.start_point[0] + 1, "package": package})
            recognized_packages.add(package)
            handled_roots.add(root.start_byte)

        for node in _walk_nodes(tree.root_node):
            if node.type not in {"simple_identifier", "identifier"} or node.start_byte in handled_roots:
                continue
            package = bindings.get(_text(raw, node).casefold())
            if package is not None:
                current = node.parent
                under_import = False
                while current is not None:
                    if current.type == "import_declaration":
                        under_import = True
                        break
                    current = current.parent
                if not under_import:
                    uncertain_packages.add(package)
        uncertain_packages.update(bound_packages - recognized_packages)
    cli_entrypoints = {
        entrypoint
        for candidates in cli_candidates.values()
        if len(candidates) == 1
        for entrypoint in candidates
    }
    return calls, skips, uncertain_packages, recognized_packages, cli_entrypoints


def _walk_nodes(root: Node):
    stack = [root]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(current.named_children)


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
        source = read_bytes_or_none(path)
        if source is None:
            scan_skips.append({"path": relative, "reason": "Go source was unreadable"})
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
        if edge.confidence not in {"resolved", "exact"}:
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
    """Add conservative ecosystem reachability while retaining every SCA finding."""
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
        npm_calls, npm_skips, npm_uncertain_packages, npm_cli_entrypoints = _js_imported_packages(repo_path)
        npm_reachable, npm_graph_reason = _reachable_import_callers(
            call_graph, npm_calls, endpoints or [], {"javascript", "typescript"}, "JavaScript/TypeScript",
            cli_entrypoints=npm_cli_entrypoints,
        )
    else:
        npm_reachable, npm_graph_reason, npm_uncertain_packages, npm_cli_entrypoints = set(), None, set(), set()

    cargo_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "crates.io"
    ]
    if cargo_findings:
        cargo_names = {
            finding["package"] for finding in cargo_findings
            if isinstance(finding.get("package"), str)
        }
        cargo_calls, cargo_skips, cargo_uncertain_packages, cargo_cli_entrypoints = _rust_imported_packages(
            repo_path, cargo_names
        )
        cargo_reachable, cargo_graph_reason = _reachable_import_callers(
            call_graph, cargo_calls, endpoints or [], {"rust"}, "Rust",
            cli_entrypoints=cargo_cli_entrypoints,
        )
    else:
        cargo_calls, cargo_skips, cargo_uncertain_packages, cargo_cli_entrypoints = [], [], set(), set()
        cargo_reachable, cargo_graph_reason = set(), None

    pypi_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "pypi"
    ]
    if pypi_findings:
        pypi_names = {
            finding["package"] for finding in pypi_findings
            if isinstance(finding.get("package"), str)
        }
        (pypi_calls, pypi_skips, pypi_uncertain_packages,
         pypi_recognized_packages, pypi_cli_entrypoints) = _python_imported_packages(
            repo_path, pypi_names
        )
        pypi_reachable, pypi_graph_reason = _reachable_import_callers(
            call_graph, pypi_calls, endpoints or [], {"python"}, "Python",
            cli_entrypoints=pypi_cli_entrypoints,
        )
    else:
        (pypi_calls, pypi_skips, pypi_uncertain_packages,
         pypi_recognized_packages, pypi_cli_entrypoints) = [], [], set(), set(), set()
        pypi_reachable, pypi_graph_reason = set(), None

    maven_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "maven"
    ]
    if maven_findings:
        maven_names = {
            finding["package"] for finding in maven_findings
            if isinstance(finding.get("package"), str)
        }
        # Maven group IDs commonly own several artifacts. Include the
        # repository's complete pinned Maven inventory so a vulnerable
        # artifact is not credited for calls to a sibling artifact that has
        # no advisory finding of its own.
        from .vulnerabilities import _parse_maven_pins

        maven_names.update(name for name, _version, _ecosystem in _parse_maven_pins(repo_path))
        (maven_calls, maven_skips, maven_uncertain_packages,
         maven_recognized_packages, maven_cli_entrypoints) = _java_imported_packages(repo_path, maven_names)
        (kotlin_calls, kotlin_skips, kotlin_uncertain,
         kotlin_recognized, kotlin_cli_entrypoints) = _kotlin_imported_packages(repo_path, maven_names)
        maven_calls.extend(kotlin_calls)
        maven_skips.extend(kotlin_skips)
        maven_uncertain_packages.update(kotlin_uncertain)
        maven_recognized_packages.update(kotlin_recognized)
        maven_cli_entrypoints.update(kotlin_cli_entrypoints)
        maven_reachable, maven_graph_reason = _reachable_import_callers(
            call_graph, maven_calls, endpoints or [], {"java", "kotlin"}, "Java/Kotlin",
            cli_entrypoints=maven_cli_entrypoints,
        )
    else:
        maven_calls, maven_skips, maven_uncertain_packages, maven_recognized_packages, maven_cli_entrypoints = (
            [], [], set(), set(), set()
        )
        maven_reachable, maven_graph_reason = set(), None

    nuget_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "nuget"
    ]
    if nuget_findings:
        from .vulnerabilities import _parse_nuget_pins

        nuget_names = {
            finding["package"] for finding in nuget_findings
            if isinstance(finding.get("package"), str)
        }
        nuget_names.update(name for name, _version, _ecosystem_name in _parse_nuget_pins(repo_path))
        (nuget_calls, nuget_skips, nuget_uncertain_packages,
         nuget_recognized_packages, nuget_cli_entrypoints) = (
            _nuget_imported_packages(repo_path, nuget_names)
        )
        nuget_reachable, nuget_graph_reason = _reachable_import_callers(
            call_graph, nuget_calls, endpoints or [], {"csharp"}, "C#",
            cli_entrypoints=nuget_cli_entrypoints,
        )
    else:
        (nuget_calls, nuget_skips, nuget_uncertain_packages,
         nuget_recognized_packages, nuget_cli_entrypoints) = [], [], set(), set(), set()
        nuget_reachable, nuget_graph_reason = set(), None

    packagist_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "packagist"
    ]
    if packagist_findings:
        from .vulnerabilities import _parse_composer_pins

        packagist_names = {
            finding["package"] for finding in packagist_findings
            if isinstance(finding.get("package"), str)
        }
        packagist_names.update(
            name for name, _version, _ecosystem_name in _parse_composer_pins(repo_path)
        )
        (packagist_calls, packagist_skips, packagist_uncertain_packages,
         packagist_recognized_packages, packagist_cli_entrypoints) = (
            _packagist_imported_packages(repo_path, packagist_names)
        )
        packagist_reachable, packagist_graph_reason = _reachable_import_callers(
            call_graph, packagist_calls, endpoints or [], {"php"}, "PHP",
            cli_entrypoints=packagist_cli_entrypoints,
        )
    else:
        (packagist_calls, packagist_skips, packagist_uncertain_packages,
         packagist_recognized_packages, packagist_cli_entrypoints) = [], [], set(), set(), set()
        packagist_reachable, packagist_graph_reason = set(), None

    rubygems_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "rubygems"
    ]
    if rubygems_findings:
        from .vulnerabilities import _parse_gemfile_lock_pins

        rubygems_names = {
            finding["package"] for finding in rubygems_findings
            if isinstance(finding.get("package"), str)
        }
        rubygems_names.update(name for name, _version, _ecosystem_name in _parse_gemfile_lock_pins(repo_path))
        (rubygems_calls, rubygems_skips, rubygems_uncertain_packages,
         rubygems_recognized_packages, rubygems_method_names, rubygems_cli_entrypoints) = (
            _ruby_imported_packages(repo_path, rubygems_names)
        )
        rubygems_reachable, rubygems_graph_reason = _reachable_import_callers(
            call_graph, rubygems_calls, endpoints or [], {"ruby"}, "Ruby", rubygems_method_names,
            cli_entrypoints=rubygems_cli_entrypoints,
        )
    else:
        (rubygems_calls, rubygems_skips, rubygems_uncertain_packages,
         rubygems_recognized_packages, rubygems_cli_entrypoints) = [], [], set(), set(), set()
        rubygems_method_names = {}
        rubygems_reachable, rubygems_graph_reason = set(), None

    swift_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "swifturl"
    ]
    if swift_findings:
        from .vulnerabilities import _parse_swift_package_resolved_pins

        swift_names = {
            finding["package"] for finding in swift_findings
            if isinstance(finding.get("package"), str)
        }
        swift_names.update(name for name, _version, _ecosystem_name in _parse_swift_package_resolved_pins(repo_path))
        (swift_calls, swift_skips, swift_uncertain_packages,
         swift_recognized_packages, swift_cli_entrypoints) = (
            _swift_imported_packages(repo_path, swift_names)
        )
        swift_reachable, swift_graph_reason = _reachable_import_callers(
            call_graph, swift_calls, endpoints or [], {"swift"}, "Swift",
            cli_entrypoints=swift_cli_entrypoints,
        )
    else:
        (swift_calls, swift_skips, swift_uncertain_packages,
         swift_recognized_packages, swift_cli_entrypoints) = [], [], set(), set(), set()
        swift_reachable, swift_graph_reason = set(), None

    vcpkg_findings = [
        finding for finding in findings
        if isinstance(finding, dict) and _ecosystem(finding) == "vcpkg"
    ]
    if vcpkg_findings:
        from .vulnerabilities import _parse_vcpkg_pins

        vcpkg_names = {
            finding["package"] for finding in vcpkg_findings
            if isinstance(finding.get("package"), str)
        }
        vcpkg_names.update(name for name, _version, _ecosystem_name in _parse_vcpkg_pins(repo_path))
        (vcpkg_calls, vcpkg_skips, vcpkg_uncertain_packages,
         vcpkg_recognized_packages, vcpkg_cli_entrypoints) = (
            _vcpkg_imported_packages(repo_path, vcpkg_names)
        )
        vcpkg_reachable, vcpkg_graph_reason = _reachable_import_callers(
            call_graph, vcpkg_calls, endpoints or [], {"c", "cpp"}, "C/C++",
            cli_entrypoints=vcpkg_cli_entrypoints,
        )
    else:
        (vcpkg_calls, vcpkg_skips, vcpkg_uncertain_packages,
         vcpkg_recognized_packages, vcpkg_cli_entrypoints) = [], [], set(), set(), set()
        vcpkg_reachable, vcpkg_graph_reason = set(), None

    for finding in findings:
        if not isinstance(finding, dict):
            continue
        if scan_skips and _ecosystem(finding) == "go":
            finding.setdefault("reachability_scan_skips", scan_skips[:20])
        if npm_skips and _ecosystem(finding) == "npm":
            finding.setdefault("reachability_scan_skips", npm_skips[:20])
        if cargo_skips and _ecosystem(finding) == "crates.io":
            finding.setdefault("reachability_scan_skips", cargo_skips[:20])
        if pypi_skips and _ecosystem(finding) == "pypi":
            finding.setdefault("reachability_scan_skips", pypi_skips[:20])
        if maven_skips and _ecosystem(finding) == "maven":
            finding.setdefault("reachability_scan_skips", maven_skips[:20])
        if nuget_skips and _ecosystem(finding) == "nuget":
            finding.setdefault("reachability_scan_skips", nuget_skips[:20])
        if packagist_skips and _ecosystem(finding) == "packagist":
            finding.setdefault("reachability_scan_skips", packagist_skips[:20])
        if rubygems_skips and _ecosystem(finding) == "rubygems":
            finding.setdefault("reachability_scan_skips", rubygems_skips[:20])
        if swift_skips and _ecosystem(finding) == "swifturl":
            finding.setdefault("reachability_scan_skips", swift_skips[:20])
        if vcpkg_skips and _ecosystem(finding) == "vcpkg":
            finding.setdefault("reachability_scan_skips", vcpkg_skips[:20])
        affected = finding.get("go_affected_imports")
        if _ecosystem(finding) == "npm":
            package_name = finding.get("package")
            matches = [call for call in npm_calls if call.get("package") == package_name]
            affected_symbols = finding.get("npm_affected_symbols")
            if isinstance(affected_symbols, list) and affected_symbols:
                affected = {value.strip().removesuffix("()") for value in affected_symbols
                            if isinstance(value, str) and value.strip()}
                symbol_matches = [
                    call for call in matches
                    if isinstance(call.get("symbol"), str)
                    and any(
                        call["symbol"] == symbol or call["symbol"].endswith("." + symbol)
                        for symbol in affected
                    )
                ]
                if symbol_matches and npm_graph_reason is None:
                    reached_calls = [
                        call for call in symbol_matches
                        if (call["file"], call["caller"]) in npm_reachable
                    ]
                    if reached_calls:
                        finding["reachability"] = {
                            "status": "vulnerable_symbol_reachable",
                            "basis": "a structured npm affected export is called on an Aletheore route- or verified CLI-entrypoint-reachable path",
                            "calls": [
                                {"path": call["file"], "line": call["line"], "symbol": call["symbol"]}
                                for call in reached_calls[:10]
                            ],
                        }
                    else:
                        finding["reachability"] = {
                            "status": "vulnerable_symbol_call_unresolved",
                            "basis": "a structured npm affected export call was found, but no route or verified CLI-entrypoint graph path was resolved",
                            "calls": [
                                {"path": call["file"], "line": call["line"], "symbol": call["symbol"]}
                                for call in symbol_matches[:10]
                            ],
                        }
                elif matches and any(not isinstance(call.get("symbol"), str) for call in matches):
                    finding["reachability"] = {
                        "status": "unknown",
                        "basis": "npm package use was found but the imported export could not be resolved precisely enough to compare with the advisory's affected symbols",
                    }
                elif npm_skips or package_name in npm_uncertain_packages:
                    finding["reachability"] = {
                        "status": "unknown",
                        "basis": "the bounded JavaScript/TypeScript pass skipped files or found indirect npm use, so affected-export absence is inconclusive",
                    }
                elif npm_graph_reason is not None:
                    finding["reachability"] = {"status": "unknown", "basis": npm_graph_reason}
                else:
                    finding["reachability"] = {
                        "status": "no_static_vulnerable_symbol_call",
                        "basis": "no direct call matching a structured npm affected export was found through the package import",
                    }
                continue
            if matches and npm_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in npm_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct call or constructor through an npm package import, require, or literal dynamic import is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a direct call or constructor through an npm package import, require, or literal dynamic import was found, but no route-reachable graph path was resolved",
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
                    "basis": "no direct call through a matching npm import or require was found, and no supported indirect or dynamic use was detected",
                }
            continue
        if _ecosystem(finding) == "crates.io":
            package_name = finding.get("package")
            matches = [call for call in cargo_calls if call.get("package") == package_name]
            affected_functions = finding.get("cargo_affected_functions")
            affected_symbols = {
                _canonical_rust_symbol(value)
                for value in affected_functions if isinstance(value, str)
            } if isinstance(affected_functions, list) else set()
            if affected_symbols:
                symbol_matches = [
                    call for call in matches
                    if isinstance(call.get("symbol"), str)
                    and _canonical_rust_symbol(call["symbol"]) in affected_symbols
                ]
                if symbol_matches and cargo_graph_reason is None:
                    reached_calls = [
                        call for call in symbol_matches
                        if (call["file"], call["caller"]) in cargo_reachable
                    ]
                    if reached_calls:
                        finding["reachability"] = {
                            "status": "vulnerable_symbol_reachable",
                            "basis": "a RustSec affected function is directly called on an Aletheore route- or CLI-reachable call path",
                            "calls": [
                                {"path": call["file"], "line": call["line"], "symbol": call["symbol"]}
                                for call in reached_calls[:10]
                            ],
                        }
                    else:
                        finding["reachability"] = {
                            "status": "vulnerable_symbol_unresolved",
                            "basis": "a RustSec affected function call was found, but no route- or CLI-reachable graph path was resolved",
                            "calls": [
                                {"path": call["file"], "line": call["line"], "symbol": call["symbol"]}
                                for call in symbol_matches[:10]
                            ],
                        }
                elif symbol_matches:
                    finding["reachability"] = {"status": "unknown", "basis": cargo_graph_reason}
                elif cargo_skips:
                    finding["reachability"] = {
                        "status": "unknown",
                        "basis": "the bounded Rust source or manifest pass skipped files, so absence of a vulnerable function call is inconclusive",
                    }
                elif package_name in cargo_uncertain_packages:
                    finding["reachability"] = {
                        "status": "unknown",
                        "basis": "the Cargo crate is used indirectly or through macro/trait dispatch, outside the direct vulnerable-function model",
                    }
                elif cargo_graph_reason is not None:
                    finding["reachability"] = {"status": "unknown", "basis": cargo_graph_reason}
                else:
                    finding["reachability"] = {
                        "status": "no_static_vulnerable_symbol_call",
                        "basis": "no direct call to a RustSec-listed affected function was found through the matching Cargo crate import",
                    }
                continue
            if matches and cargo_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in cargo_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct call through a Cargo crate import is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a direct call through a Cargo crate import was found, but no route-reachable graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": cargo_graph_reason}
            elif cargo_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded Rust source or manifest pass skipped files, so absence of a direct crate call is inconclusive",
                }
            elif package_name in cargo_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the Cargo crate binding is used indirectly or through macro dispatch, outside the direct-call model",
                }
            elif cargo_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": cargo_graph_reason}
            else:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "no direct call through a matching declared Cargo crate import was found, and no supported indirect crate use was detected",
                }
            continue
        if _ecosystem(finding) == "pypi":
            package_name = finding.get("package")
            matches = [call for call in pypi_calls if call.get("package") == package_name]
            affected_imports = finding.get("pypi_affected_imports")
            if isinstance(affected_imports, list) and affected_imports:
                affected_symbols = {
                    item.get("symbol") for item in affected_imports
                    if isinstance(item, dict) and isinstance(item.get("symbol"), str)
                }
                symbol_matches = [
                    call for call in matches
                    if isinstance(call.get("symbol"), str)
                    and any(
                        call["symbol"] == symbol or call["symbol"].startswith(symbol + ".")
                        for symbol in affected_symbols
                    )
                ]
                if symbol_matches and pypi_graph_reason is None:
                    reached_calls = [
                        call for call in symbol_matches
                        if (call["file"], call["caller"]) in pypi_reachable
                    ]
                    if reached_calls:
                        finding["reachability"] = {
                            "status": "vulnerable_symbol_reachable",
                            "basis": "a direct call to an OSV-listed vulnerable Python import attribute is on an Aletheore route- or verified CLI-entrypoint-reachable call path",
                            "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                        }
                    else:
                        finding["reachability"] = {
                            "status": "vulnerable_symbol_call_unresolved",
                            "basis": "a direct call to an OSV-listed vulnerable Python import attribute was found, but no route or verified CLI-entrypoint graph path was resolved",
                            "calls": [{"path": call["file"], "line": call["line"]} for call in symbol_matches[:10]],
                        }
                elif matches and any(not isinstance(call.get("symbol"), str) for call in matches):
                    finding["reachability"] = {
                        "status": "unknown",
                        "basis": "a package call was found but its imported symbol could not be resolved precisely enough to compare with the advisory's affected imports",
                    }
                elif pypi_skips or package_name in pypi_uncertain_packages:
                    finding["reachability"] = {
                        "status": "unknown",
                        "basis": "the bounded Python source pass skipped or could not resolve imports, so vulnerable-symbol absence is inconclusive",
                    }
                elif pypi_graph_reason is not None:
                    finding["reachability"] = {"status": "unknown", "basis": pypi_graph_reason}
                else:
                    finding["reachability"] = {
                        "status": "no_static_affected_symbol_call",
                        "basis": "no direct call matching an OSV-listed vulnerable Python import attribute was found in statically resolved imports",
                    }
                continue
            if matches and pypi_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in pypi_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct call through an exactly normalized PyPI import root is on an Aletheore route- or verified CLI-entrypoint-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a direct call through an exactly normalized PyPI import root was found, but no route or verified CLI-entrypoint graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": pypi_graph_reason}
            elif pypi_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded Python source pass skipped files, so absence of a direct package call is inconclusive",
                }
            elif package_name in pypi_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the PyPI import is used indirectly, dynamically, or shadowed by a local module, outside the direct-call model",
                }
            elif package_name in pypi_recognized_packages and pypi_graph_reason is None:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "an exactly normalized PyPI import root was found, but no direct package call was identified",
                }
            else:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the PyPI distribution may expose a differently named import module, so absence of a matching module is inconclusive",
                }
            continue
        if _ecosystem(finding) == "maven":
            package_name = finding.get("package")
            matches = [call for call in maven_calls if call.get("package") == package_name]
            if matches and maven_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in maven_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct call through a uniquely mapped Java/Kotlin Maven import is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a direct call through a uniquely mapped Java/Kotlin Maven import was found, but no route-reachable graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": maven_graph_reason}
            elif maven_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded Java/Kotlin source pass skipped files, so absence of a direct Maven package call is inconclusive",
                }
            elif package_name in maven_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the Java/Kotlin Maven import is ambiguous, wildcard-bound, or used indirectly outside the direct-call model",
                }
            elif maven_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": maven_graph_reason}
            elif package_name in maven_recognized_packages:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "a unique Maven group-to-Java/Kotlin-import mapping was found, but no supported direct call through that import was identified",
                }
            else:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the Maven group ID did not map uniquely to a Java/Kotlin import prefix, so absence of a package call is inconclusive",
                }
            continue
        if _ecosystem(finding) == "nuget":
            package_name = finding.get("package")
            matches = [call for call in nuget_calls if call.get("package") == package_name]
            if matches and nuget_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in nuget_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct call through an exact NuGet-ID/C# namespace match is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "an exact NuGet-ID/C# namespace call was found, but no route-reachable graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": nuget_graph_reason}
            elif nuget_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded C# source pass skipped files, so absence of a direct NuGet call is inconclusive",
                }
            elif package_name in nuget_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the NuGet package-to-C# namespace match is ambiguous or outside the exact-name model",
                }
            elif nuget_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": nuget_graph_reason}
            elif package_name in nuget_recognized_packages:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "an exact NuGet-ID/C# namespace import was found, but no supported fully qualified call through it was identified",
                }
            else:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "NuGet package IDs do not generally identify CLR namespaces, so no exact C# namespace mapping was found",
                }
            continue
        if _ecosystem(finding) == "packagist":
            package_name = finding.get("package")
            matches = [call for call in packagist_calls if call.get("package") == package_name]
            if matches and packagist_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in packagist_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a PHP call resolved through Composer's exact PSR-4/PSR-0 autoload mapping is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a Composer-mapped PHP package call was found, but no route-reachable graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": packagist_graph_reason}
            elif packagist_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded PHP source or Composer lock pass skipped files, so absence of a package call is inconclusive",
                }
            elif package_name in packagist_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "Composer autoload prefixes overlap or the PHP call is outside the resolved direct-call model",
                }
            elif packagist_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": packagist_graph_reason}
            elif package_name in packagist_recognized_packages:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "Composer declared a unique PSR-4/PSR-0 prefix for this package, but no supported direct call through an imported class or fully qualified name was identified",
                }
            else:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "no exact Composer PSR-4/PSR-0 namespace mapping was available for this package",
                }
            continue
        if _ecosystem(finding) == "rubygems":
            package_name = finding.get("package")
            matches = [call for call in rubygems_calls if call.get("package") == package_name]
            if matches and rubygems_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in rubygems_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct Ruby call through an exact require and canonical gem constant is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a direct RubyGems call was found, but no route-reachable graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": rubygems_graph_reason}
            elif rubygems_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded Ruby source or Gemfile.lock pass skipped files, so absence of a package call is inconclusive",
                }
            elif package_name in rubygems_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the RubyGems binding uses an alias, metaprogramming, or a noncanonical gem-to-constant name, outside the direct-call model",
                }
            elif rubygems_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": rubygems_graph_reason}
            elif package_name in rubygems_recognized_packages:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "an exact require and canonical gem constant were found, but no supported direct call through the constant was identified",
                }
            else:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "Ruby gem name to top-level constant mapping is not canonical or was not found",
                }
            continue
        if _ecosystem(finding) == "swifturl":
            package_name = finding.get("package")
            matches = [call for call in swift_calls if call.get("package") == package_name]
            if matches and swift_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in swift_reachable]
                if reached_calls:
                    finding["reachability"] = {
                        "status": "package_call_reachable",
                        "basis": "a direct Swift call through an exactly matched SwiftPM product import is on an Aletheore route-reachable call path; this does not identify an advisory-vulnerable symbol",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in reached_calls[:10]],
                    }
                else:
                    finding["reachability"] = {
                        "status": "package_call_unresolved",
                        "basis": "a direct Swift package call was found, but no route-reachable graph path was resolved",
                        "calls": [{"path": call["file"], "line": call["line"]} for call in matches[:10]],
                    }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": swift_graph_reason}
            elif swift_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded Swift source, Package.swift, or Package.resolved pass skipped files, so absence of a package call is inconclusive",
                }
            elif package_name in swift_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the Swift package is imported indirectly or its product-to-package mapping is ambiguous, outside the direct-call model",
                }
            elif swift_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": swift_graph_reason}
            elif package_name in swift_recognized_packages:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "a unique SwiftPM product import was found, but no supported direct module-qualified call was identified",
                }
            else:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "no exact Package.resolved identity and Package.swift product mapping was available for this SwiftURL package",
                }
            continue
        if _ecosystem(finding) == "vcpkg":
            package_name = finding.get("package")
            matches = [call for call in vcpkg_calls if call.get("package") == package_name]
            if matches and vcpkg_graph_reason is None:
                reached_calls = [call for call in matches if (call["file"], call["caller"]) in vcpkg_reachable]
                finding["reachability"] = {
                    "status": "package_call_reachable" if reached_calls else "package_call_unresolved",
                    "basis": (
                        "a direct call through the recognized vcpkg C/C++ header/API pair is on an Aletheore route- or CLI-reachable call path; this does not identify an advisory-vulnerable symbol"
                        if reached_calls else
                        "a direct call through the recognized vcpkg C/C++ header/API pair was found, but no route or CLI-reachable graph path was resolved"
                    ),
                    "calls": [
                        {"path": call["file"], "line": call["line"]}
                        for call in (reached_calls or matches)[:10]
                    ],
                }
            elif matches:
                finding["reachability"] = {"status": "unknown", "basis": vcpkg_graph_reason}
            elif vcpkg_skips:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the bounded C/C++ source pass skipped files, so absence of a direct package call is inconclusive",
                }
            elif package_name in vcpkg_uncertain_packages:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "the vcpkg package is used through an indirect or unsupported C/C++ API pattern",
                }
            elif vcpkg_graph_reason is not None:
                finding["reachability"] = {"status": "unknown", "basis": vcpkg_graph_reason}
            elif package_name in vcpkg_recognized_packages:
                finding["reachability"] = {
                    "status": "no_static_package_call",
                    "basis": "the vcpkg port has an exact header/API mapping, but no supported direct call through that API was identified",
                }
            else:
                finding["reachability"] = {
                    "status": "unknown",
                    "basis": "no exact vcpkg port-to-C/C++ public-header/API mapping is available",
                }
            continue
        if _ecosystem(finding) != "go" or not isinstance(affected, list):
            finding["reachability"] = {
                "status": "unknown",
                "basis": "no vulnerable-symbol or package-call adapter is available for this ecosystem",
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

