"""Native checks for network calls with no visible finite deadline.

The check is deliberately local: it recognizes common HTTP APIs and timeout
options at the call site. It does not infer a client's configured defaults.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tree_sitter import Language, Node, Parser
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_go
import tree_sitter_typescript

from aletheore.safe_io import read_bytes_or_none
from aletheore.scanner.graph import _iter_source_files

_JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
_JS = Language(tree_sitter_javascript.language())
_TS = Language(tree_sitter_typescript.language_typescript())
_TSX = Language(tree_sitter_typescript.language_tsx())
_GO = Language(tree_sitter_go.language())
_JAVA = Language(tree_sitter_java.language())


def _finding(path: str, line: int, language: str, *, subprocess: bool = False) -> dict:
    go = language == "go"
    if subprocess:
        rule_id = {
            "python": "python-subprocess-no-timeout",
            "javascript": "javascript-subprocess-no-timeout",
            "typescript": "javascript-subprocess-no-timeout",
            "go": "go-subprocess-no-timeout",
        }[language]
        tool = "aletheore_subprocess_timeout"
        message = "This subprocess call has no finite timeout visible at the call site. Add a deadline and handle expiry."
    else:
        rule_id = {
            "python": "python-http-no-timeout",
            "javascript": "javascript-http-no-timeout",
            "typescript": "javascript-http-no-timeout",
            "go": "go-http-no-timeout",
            "java": "java-http-no-timeout",
        }[language]
        tool = "aletheore_network_timeout"
        message = (
            "This network call has no finite deadline visible at the call site. "
            "Pass a timeout, deadline, or abort signal, or configure and document a finite client default."
        )
    return {
        "tool": tool,
        "rule_id": rule_id,
        "rule_name": "Subprocess call has no explicit timeout" if subprocess else "HTTP request has no explicit timeout",
        "severity": "info" if subprocess else "warning" if go else "info",
        "type": "reliability",
        "category": "reliability",
        "confidence": "LOW" if subprocess else "HIGH" if go else "MEDIUM",
        "path": path,
        "line": line,
        "message": message,
    }


def _python_findings(source: str, relative: str) -> tuple[list[dict], str | None]:
    try:
        tree = ast.parse(source, filename=relative)
    except (SyntaxError, RecursionError, ValueError) as exc:
        return [], f"Python source could not be parsed ({type(exc).__name__})"

    request_modules: set[str] = set()
    urllib_modules: set[str] = set()
    subprocess_modules: set[str] = set()
    direct_requests: set[str] = set()
    direct_urlopen: set[str] = set()
    direct_subprocess: set[str] = set()
    direct_sessions: set[str] = set()
    for item in tree.body:
        if isinstance(item, ast.Import):
            for alias in item.names:
                if alias.name == "requests":
                    request_modules.add(alias.asname or alias.name)
                elif alias.name == "urllib.request":
                    if alias.asname:
                        urllib_modules.add(alias.asname)
                elif alias.name == "subprocess":
                    subprocess_modules.add(alias.asname or alias.name)
        elif isinstance(item, ast.ImportFrom):
            if item.module == "requests":
                direct_requests.update(a.asname or a.name for a in item.names if a.name in {"get", "post", "put", "patch", "delete"})
                direct_sessions.update(a.asname or a.name for a in item.names if a.name == "Session")
            elif item.module == "urllib.request":
                direct_urlopen.update(a.asname or a.name for a in item.names if a.name == "urlopen")
            elif item.module == "subprocess":
                direct_subprocess.update(
                    a.asname or a.name for a in item.names
                    if a.name in {"run", "check_output"}
                )

    session_names: set[str] = set()
    other_assigned_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = node.value
            constructor = value.func if isinstance(value, ast.Call) else None
            is_session = isinstance(constructor, ast.Name) and constructor.id in direct_sessions
            is_session = is_session or (
                isinstance(constructor, ast.Attribute)
                and constructor.attr == "Session"
                and isinstance(constructor.value, ast.Name)
                and constructor.value.id in request_modules
            )
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = {target.id for target in targets if isinstance(target, ast.Name)}
            if is_session:
                session_names.update(names)
            else:
                other_assigned_names.update(names)
    # An alias that is rebound anywhere in the file is not safe to treat as a
    # requests Session at every call site without path-sensitive assignment data.
    session_names.difference_update(other_assigned_names)

    found = []
    methods = {"get", "post", "put", "patch", "delete", "head", "options", "request"}
    for node in (item for item in ast.walk(tree) if isinstance(item, ast.Call)):
        fn = node.func
        supported = False
        is_subprocess = False
        if isinstance(fn, ast.Attribute) and fn.attr in methods:
            supported = isinstance(fn.value, ast.Name) and fn.value.id in request_modules
            supported = supported or isinstance(fn.value, ast.Name) and fn.value.id in session_names
            if isinstance(fn.value, ast.Call):
                constructor = fn.value.func
                supported = supported or (
                    isinstance(constructor, ast.Name) and constructor.id in direct_sessions
                ) or (
                    isinstance(constructor, ast.Attribute)
                    and constructor.attr == "Session"
                    and isinstance(constructor.value, ast.Name)
                    and constructor.value.id in request_modules
                )
        elif isinstance(fn, ast.Attribute) and fn.attr == "urlopen":
            owner = fn.value
            supported = isinstance(owner, ast.Attribute) and owner.attr == "request" and isinstance(owner.value, ast.Name) and owner.value.id == "urllib"
            supported = supported or isinstance(owner, ast.Name) and owner.id in urllib_modules
        elif isinstance(fn, ast.Name):
            supported = fn.id in direct_requests or fn.id in direct_urlopen
        if isinstance(fn, ast.Attribute) and fn.attr in {"run", "check_output"}:
            is_subprocess = isinstance(fn.value, ast.Name) and fn.value.id in subprocess_modules
        elif isinstance(fn, ast.Name):
            is_subprocess = fn.id in direct_subprocess
        if supported and not any(keyword.arg == "timeout" for keyword in node.keywords):
            found.append(_finding(relative, node.lineno, "python"))
        elif is_subprocess and not any(
            keyword.arg == "timeout" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None)
            for keyword in node.keywords
        ):
            found.append(_finding(relative, node.lineno, "python", subprocess=True))
    return found, None


def _text(source: bytes, node: Node | None) -> str:
    return "" if node is None else source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _descendants(node: Node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _js_options_are_bounded(source: bytes, arguments: Node, method: str, callee: str = "") -> bool:
    values = arguments.named_children
    if method in {"fetch", "subprocess"}:
        option_index = 1
    elif method == "axios":
        axios_method = callee.rsplit(".", 1)[-1]
        if axios_method == "request":
            option_index = 0
        elif axios_method in {"post", "put", "patch"}:
            option_index = 2
        else:
            # axios.get/delete(url, config), plus head/options(url, config).
            option_index = 1
    else:
        return False
    option = values[option_index] if len(values) > option_index else None
    if option is None or option.type != "object":
        return False
    for item in option.named_children:
        if item.type not in {"pair", "pair_pattern"}:
            continue
        key = item.child_by_field_name("key")
        value = item.child_by_field_name("value")
        key_text = _text(source, key).strip("\"'` ")
        if method == "fetch" and key_text == "signal" and value is not None:
            for nested in _descendants(value):
                if nested.type == "call_expression":
                    callee = nested.child_by_field_name("function")
                    if _text(source, callee) == "AbortSignal.timeout":
                        return True
        if method != "fetch" and key_text == "timeout" and value is not None:
            if value.type not in {"null", "undefined"} and _text(source, value).strip() not in {"0", "false"}:
                return True
    return False


def _javascript_findings(source: bytes, relative: str, language: str) -> tuple[list[dict], str | None]:
    parser_language = _TSX if relative.endswith(".tsx") else _TS if relative.endswith((".ts", ".mts", ".cts")) else _JS
    tree = Parser(parser_language).parse(source)
    if tree.root_node.has_error:
        return [], "JavaScript/TypeScript source did not parse cleanly"
    found = []
    for node in _descendants(tree.root_node):
        if node.type != "call_expression":
            continue
        callee = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        if callee is None or args is None:
            continue
        name = _text(source, callee)
        subprocess = name in {"child_process.exec", "child_process.execSync"}
        if subprocess:
            method = "subprocess"
        elif name == "fetch":
            method = "fetch"
        elif name.startswith("axios.") and name.rsplit(".", 1)[-1] in {"get", "post", "put", "patch", "delete", "request"}:
            method = "axios"
        else:
            continue
        if not _js_options_are_bounded(source, args, method, name):
            found.append(_finding(relative, node.start_point.row + 1, language, subprocess=subprocess))
    return found, None


def _go_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_GO).parse(source)
    if tree.root_node.has_error:
        return [], "Go source did not parse cleanly"
    aliases: set[str] = set()
    exec_aliases: set[str] = set()
    for node in _descendants(tree.root_node):
        if node.type != "import_spec":
            continue
        path = next((c for c in node.named_children if c.type == "interpreted_string_literal"), None)
        import_path = _text(source, path).strip('"')
        alias = next((c for c in node.named_children if c.type == "package_identifier"), None)
        if import_path == "net/http":
            aliases.add(_text(source, alias) if alias is not None else "http")
        elif import_path == "os/exec":
            exec_aliases.add(_text(source, alias) if alias is not None else "exec")
    found = []
    for node in _descendants(tree.root_node):
        if node.type != "call_expression":
            continue
        fn = node.child_by_field_name("function")
        if fn is None or fn.type != "selector_expression":
            continue
        operand = fn.child_by_field_name("operand")
        selector = fn.child_by_field_name("field")
        if _text(source, operand) in aliases and _text(source, selector) in {"Get", "Post", "PostForm", "Head"}:
            found.append(_finding(relative, node.start_point.row + 1, "go"))
        elif _text(source, operand) in exec_aliases and _text(source, selector) in {"Command", "CommandContext"}:
            args = node.child_by_field_name("arguments")
            values = args.named_children if args is not None else []
            unbounded = _text(source, selector) == "Command"
            if _text(source, selector) == "CommandContext" and values:
                unbounded = _text(source, values[0]) in {"context.Background()", "context.TODO()"}
            if unbounded:
                found.append(_finding(relative, node.start_point.row + 1, "go", subprocess=True))
    return found, None


def _java_findings(source: bytes, relative: str) -> tuple[list[dict], str | None]:
    tree = Parser(_JAVA).parse(source)
    if tree.root_node.has_error:
        return [], "Java source did not parse cleanly"
    found = []
    for node in _descendants(tree.root_node):
        if node.type != "method_invocation":
            continue
        method_name = _text(source, node.child_by_field_name("name"))
        if method_name in {"send", "sendAsync"}:
            body = node
            while body is not None and body.type not in {"block", "method_declaration", "constructor_declaration"}:
                body = body.parent
            if body is None or body.type != "block":
                continue
            receiver = node.child_by_field_name("object")
            receiver_text = _text(source, receiver)
            if receiver is None:
                continue
            client_known = "HttpClient.newHttpClient" in receiver_text or "HttpClient.newBuilder" in receiver_text
            if receiver.type == "identifier":
                for declaration in _descendants(body):
                    if declaration.type != "variable_declarator":
                        continue
                    name = declaration.child_by_field_name("name")
                    if name is None or _text(source, name) != receiver_text:
                        continue
                    declaration_statement = declaration.parent
                    while declaration_statement is not None and declaration_statement.type != "local_variable_declaration":
                        declaration_statement = declaration_statement.parent
                    declared_type = _text(source, declaration_statement.child_by_field_name("type")) if declaration_statement else ""
                    initializer = declaration.child_by_field_name("value")
                    client_known = client_known or "HttpClient" in declared_type or (
                        initializer is not None and "HttpClient.new" in _text(source, initializer)
                    )
                    if client_known:
                        break
            if not client_known:
                continue
            args = node.child_by_field_name("arguments")
            request = args.named_children[0] if args is not None and args.named_children else None
            if request is None:
                continue
            request_text = _text(source, request)
            timed_builders: set[str] = set()
            for candidate in _descendants(body):
                if candidate.type != "method_invocation" or _text(source, candidate.child_by_field_name("name")) != "timeout":
                    continue
                builder = candidate.child_by_field_name("object")
                if builder is not None and builder.type == "identifier":
                    timed_builders.add(_text(source, builder))
            def has_request_timeout(root: Node | None) -> bool:
                return root is not None and any(
                    child.type == "method_invocation"
                    and _text(source, child.child_by_field_name("name")) == "timeout"
                    for child in _descendants(root)
                )

            request_builder = "HttpRequest.newBuilder" in request_text
            request_timed = request_builder and has_request_timeout(request)
            request_known = request_builder
            if request.type == "method_invocation" and _text(source, request.child_by_field_name("name")) == "build":
                builder = request.child_by_field_name("object")
                builder_name = _text(source, builder)
                builder_type_known = False
                if builder is not None and builder.type == "identifier":
                    for declaration in _descendants(body):
                        if declaration.type != "variable_declarator":
                            continue
                        name = declaration.child_by_field_name("name")
                        if name is None or _text(source, name) != builder_name:
                            continue
                        declaration_statement = declaration.parent
                        while declaration_statement is not None and declaration_statement.type != "local_variable_declaration":
                            declaration_statement = declaration_statement.parent
                        declared_type = _text(source, declaration_statement.child_by_field_name("type")) if declaration_statement else ""
                        builder_type_known = "HttpRequest.Builder" in declared_type
                        if builder_type_known:
                            break
                if builder_type_known:
                    request_known = True
                    request_timed = builder_name in timed_builders
            if request.type == "identifier":
                for declaration in _descendants(body):
                    if declaration.type != "variable_declarator":
                        continue
                    name = declaration.child_by_field_name("name")
                    if name is None or _text(source, name) != request_text:
                        continue
                    declaration_statement = declaration.parent
                    while declaration_statement is not None and declaration_statement.type != "local_variable_declaration":
                        declaration_statement = declaration_statement.parent
                    declared_type = _text(source, declaration_statement.child_by_field_name("type")) if declaration_statement else ""
                    initializer = declaration.child_by_field_name("value")
                    initializer_text = _text(source, initializer)
                    if "HttpRequest" in declared_type or "HttpRequest.newBuilder" in initializer_text:
                        request_known = True
                        request_timed = has_request_timeout(initializer)
                        if initializer is not None:
                            for child in _descendants(initializer):
                                if child.type == "method_invocation" and _text(source, child.child_by_field_name("name")) == "build":
                                    builder = child.child_by_field_name("object")
                                    if builder is not None and builder.type == "identifier":
                                        request_timed = request_timed or _text(source, builder) in timed_builders
                        break
            if request_known and not request_timed:
                found.append(_finding(relative, node.start_point.row + 1, "java"))
            continue
        if method_name != "openConnection":
            continue
        receiver = node.child_by_field_name("object")
        if receiver is not None and receiver.type == "object_creation_expression":
            constructed = receiver.child_by_field_name("type")
            if _text(source, constructed) == "URL":
                configured = False
                declarator = node.parent
                while declarator is not None and declarator.type not in {"variable_declarator", "method_declaration", "constructor_declaration", "static_initializer", "instance_initializer"}:
                    declarator = declarator.parent
                if declarator is not None and declarator.type == "variable_declarator":
                    variable = declarator.child_by_field_name("name")
                    name = _text(source, variable)
                    enclosing = declarator.parent
                    while enclosing is not None and enclosing.type not in {"method_declaration", "constructor_declaration", "static_initializer", "instance_initializer"}:
                        enclosing = enclosing.parent
                    configured_methods: set[str] = set()
                    if enclosing is not None and name:
                        for call in _descendants(enclosing):
                            if call.type != "method_invocation":
                                continue
                            call_receiver = call.child_by_field_name("object")
                            if call_receiver is not None and call_receiver.type == "identifier" and _text(source, call_receiver) == name:
                                called = _text(source, call.child_by_field_name("name"))
                                if called in {"setConnectTimeout", "setReadTimeout"}:
                                    configured_methods.add(called)
                    configured = configured_methods == {"setConnectTimeout", "setReadTimeout"}
                if not configured:
                    found.append(_finding(relative, node.start_point.row + 1, "java"))
    return found, None


def _analyze(path: Path, relative: str) -> tuple[list[dict], str | None]:
    source = read_bytes_or_none(path)
    if source is None:
        return [], "source file could not be read"
    suffix = path.suffix.lower()
    if suffix == ".py":
        return _python_findings(source.decode("utf-8", errors="replace"), relative)
    if suffix in _JS_EXTENSIONS:
        language = "typescript" if suffix in {".ts", ".tsx", ".mts", ".cts"} else "javascript"
        return _javascript_findings(source, relative, language)
    if suffix == ".go":
        return _go_findings(source, relative)
    if suffix == ".java":
        return _java_findings(source, relative)
    return [], None


def check_network_timeouts(repo_path: Path) -> dict:
    """Find common HTTP request calls without a visible finite timeout."""
    repo = Path(repo_path).resolve()
    findings: list[dict] = []
    skipped: list[str] = []
    suffixes = _JS_EXTENSIONS | {".py", ".go", ".java"}
    for path in _iter_source_files(repo):
        if path.suffix.lower() not in suffixes:
            continue
        relative = path.relative_to(repo).as_posix()
        try:
            file_findings, reason = _analyze(path, relative)
            findings.extend(file_findings)
            if reason:
                skipped.append(f"{relative}: {reason}")
        except Exception as exc:  # malformed repository input must not abort a scan
            skipped.append(f"{relative}: network-timeout analysis failed ({type(exc).__name__})")
    return {"checked": True, "reason": None, "findings": findings, "tools_skipped": skipped}
