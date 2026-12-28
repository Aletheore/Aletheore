"""Native candidates for DNS/TLS hostname normalization mismatches in Python."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from aletheore.safe_io import read_text_or_none
from aletheore.scanner.graph import _iter_source_files

_RELEVANT_MARKERS = (
    "idna.encode",
    "uts46",
    "idna2008_resolve",
    "server_hostname",
    "wrap_bio",
    "wrap_socket",
    "TLSStream.wrap",
    "getaddrinfo",
)


@dataclass(frozen=True)
class _Function:
    path: Path
    relative: str
    qualname: str
    node: ast.FunctionDef | ast.AsyncFunctionDef


def _scope_nodes(node: ast.AST):
    """Walk one function body without attributing nested functions to it."""
    stack = list(reversed(list(ast.iter_child_nodes(node))))
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        yield current
        stack.extend(reversed(list(ast.iter_child_nodes(current))))


def _functions(tree: ast.Module, path: Path, relative: str) -> list[_Function]:
    functions: list[_Function] = []

    def visit(body: list[ast.stmt], parent: str = "") -> None:
        for statement in body:
            if isinstance(statement, ast.ClassDef):
                visit(statement.body, f"{parent}{statement.name}.")
            elif isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = f"{parent}{statement.name}"
                functions.append(_Function(path, relative, qualname, statement))

    visit(tree.body)
    return functions


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _call_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _kw(call: ast.Call, name: str) -> ast.AST | None:
    return next((item.value for item in call.keywords if item.arg == name), None)


def _idna2008_encode(call: ast.Call) -> bool:
    if _call_name(call.func) != "idna.encode":
        return False
    return any(item.arg == "uts46" and isinstance(item.value, ast.Constant) and item.value.value is True for item in call.keywords)


def _idna2008_resolve_expr(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and (
        _call_name(node.func).endswith("idna2008_resolve") or _idna2008_encode(node)
    )


def _function_params(function: _Function) -> list[str]:
    args = function.node.args
    return [item.arg for item in [*args.posonlyargs, *args.args, *args.kwonlyargs]]


def _nested_under_control(node: ast.AST, function: _Function, parents: dict[ast.AST, ast.AST]) -> bool:
    current = parents.get(node)
    while current is not None and current is not function.node:
        if isinstance(current, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.Match)):
            return True
        current = parents.get(current)
    return False


def _resolves_idna2008(function: _Function) -> bool:
    parameters = set(_function_params(function))
    aliases = _local_aliases(function)
    encoded_names: set[str] = set()
    nodes = list(_scope_nodes(function.node))
    parents = {
        child: parent
        for parent in ast.walk(function.node)
        for child in ast.iter_child_nodes(parent)
    }
    for node in nodes:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        value = node.value
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        target_names = {target.id for target in targets if isinstance(target, ast.Name)}
        encoded_for_parameter = value is not None and any(
            isinstance(child, ast.Call)
            and _idna2008_encode(child)
            and child.args
            and bool(_canonical_names(child.args[0], aliases) & parameters)
            for child in ast.walk(value)
        )
        encoded_alias = isinstance(value, ast.Name) and value.id in encoded_names
        if encoded_for_parameter or encoded_alias:
            encoded_names.update(target_names)
        elif not _nested_under_control(node, function, parents) and not (
            value is not None and any(isinstance(item, ast.IfExp) for item in ast.walk(value))
        ):
            encoded_names.difference_update(target_names)
    for node in nodes:
        if not isinstance(node, ast.Call) or not _call_name(node.func).endswith("getaddrinfo"):
            continue
        hostname = node.args[0] if node.args else _kw(node, "host")
        if hostname is None:
            continue
        if isinstance(hostname, ast.Call) and _idna2008_encode(hostname):
            if hostname.args and _canonical_names(hostname.args[0], aliases) & parameters:
                return True
        if isinstance(hostname, ast.Name) and hostname.id in encoded_names:
            return True
    return False


def _idna_encode_line(function: _Function) -> int:
    return next(
        (node.lineno for node in _scope_nodes(function.node) if isinstance(node, ast.Call) and _idna2008_encode(node)),
        function.node.lineno,
    )


def _raw_tls_hostname_parameter(function: _Function) -> str | None:
    params = set(_function_params(function))
    if not params:
        return None
    aliases = {name: {name} for name in params}
    sanitized: set[str] = set()
    nodes = list(_scope_nodes(function.node))
    parents = {
        child: parent
        for parent in ast.walk(function.node)
        for child in ast.iter_child_nodes(parent)
    }
    assignments = sorted(
        (node for node in nodes if isinstance(node, (ast.Assign, ast.AnnAssign))),
        key=lambda node: (node.lineno, node.col_offset),
    )
    for statement in assignments:
        value = statement.value
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        target_names = {target.id for target in targets if isinstance(target, ast.Name)}
        if not target_names:
            continue
        raw_sources = _canonical_names(value, aliases) & params if value is not None else set()
        sanitized_value = value is not None and any(
            isinstance(child, ast.Call) and _idna2008_resolve_expr(child)
            for child in ast.walk(value)
        )
        if _nested_under_control(statement, function, parents):
            for name in target_names:
                aliases.setdefault(name, set()).update(raw_sources)
                sanitized.discard(name)
            continue
        for name in target_names:
            if sanitized_value:
                aliases[name] = set()
                sanitized.add(name)
            else:
                aliases[name] = set(raw_sources)
                sanitized.discard(name)

    for node in nodes:
        if not isinstance(node, ast.Call) or not _call_name(node.func).endswith(("wrap_bio", "wrap_socket")):
            continue
        hostname = _kw(node, "server_hostname")
        if hostname is None or _idna2008_resolve_expr(hostname):
            continue
        if isinstance(hostname, ast.Name) and hostname.id in sanitized:
            continue
        raw_sources = _canonical_names(hostname, aliases) & params
        if raw_sources:
            return sorted(raw_sources)[0]
    return None


def _canonical_names(node: ast.AST, aliases: dict[str, set[str]]) -> set[str]:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, {node.id})
    if isinstance(node, ast.Constant):
        return set()
    if isinstance(node, ast.Call) and _call_name(node.func) in {"str", "bytes"} and node.args:
        return _canonical_names(node.args[0], aliases)
    names: set[str] = set()
    for child in ast.iter_child_nodes(node):
        names.update(_canonical_names(child, aliases))
    return names


def _local_aliases(function: _Function) -> dict[str, set[str]]:
    aliases: dict[str, set[str]] = {}
    for node in _scope_nodes(function.node):
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and value is not None:
                aliases[target.id] = _canonical_names(value, aliases)
    return aliases


def _resolver_argument(call: ast.Call) -> ast.AST | None:
    return call.args[0] if call.args else None


def _tls_hostname_argument(call: ast.Call) -> ast.AST | None:
    return _kw(call, "hostname") or (call.args[2] if len(call.args) > 2 else None)


def _analyze_project(repo: Path) -> tuple[list[dict], list[str]]:
    functions: list[_Function] = []
    skipped: list[str] = []
    for path in _iter_source_files(repo):
        if path.suffix.lower() != ".py":
            continue
        source = read_text_or_none(path)
        if source is None:
            skipped.append(f"{path.relative_to(repo).as_posix()}: Python source could not be read")
            continue
        if not any(marker in source for marker in _RELEVANT_MARKERS):
            continue
        try:
            tree = ast.parse(source, filename=str(path))
        except (SyntaxError, RecursionError, ValueError):
            skipped.append(f"{path.relative_to(repo).as_posix()}: Python source did not parse cleanly")
            continue
        functions.extend(_functions(tree, path, path.relative_to(repo).as_posix()))

    idna_resolvers = {
        (item.relative, item.qualname.rsplit(".", 1)[-1]): item
        for item in functions
        if _resolves_idna2008(item)
    }
    raw_tls_wrappers = {
        item.qualname
        for item in functions
        if _raw_tls_hostname_parameter(item) is not None
        and not any(
            isinstance(node, ast.Call)
            and _idna2008_resolve_expr(node)
            and any(isinstance(arg, ast.Name) and arg.id == _raw_tls_hostname_parameter(item) for arg in node.args)
            for node in _scope_nodes(item.node)
        )
    }

    findings: list[dict] = []
    for caller in functions:
        aliases = _local_aliases(caller)
        resolver_calls: list[ast.Call] = []
        tls_calls: list[ast.Call] = []
        for node in _scope_nodes(caller.node):
            if not isinstance(node, ast.Call):
                continue
            called = _call_name(node.func)
            if (caller.relative, called.rsplit(".", 1)[-1]) in idna_resolvers:
                resolver_calls.append(node)
            if called in raw_tls_wrappers:
                tls_calls.append(node)
        for resolver_call in resolver_calls:
            dns_host = _resolver_argument(resolver_call)
            if dns_host is None:
                continue
            dns_names = _canonical_names(dns_host, aliases)
            for tls_call in tls_calls:
                tls_host = _tls_hostname_argument(tls_call)
                if tls_host is None or _idna2008_resolve_expr(tls_host):
                    continue
                shared_names = dns_names & _canonical_names(tls_host, aliases)
                if not shared_names:
                    continue
                resolver = idna_resolvers[(caller.relative, _call_name(resolver_call.func).rsplit(".", 1)[-1])]
                findings.append({
                    "tool": "aletheore_tls_hostname",
                    "rule_id": "python-idna-dns-tls-hostname-mismatch",
                    "rule_name": "Python DNS and TLS hostname normalization may differ",
                    "severity": "info",
                    "type": "security",
                    "category": "security",
                    "cwe": ["CWE-297"],
                    "confidence": "LOW",
                    "path": caller.relative,
                    "line": getattr(tls_call, "lineno", 1),
                    "message": "The same hostname reaches an IDNA 2008 DNS resolver and a TLS wrapper that forwards the raw hostname to Python SSL. Normalize the TLS server_hostname with the same IDNA 2008 mapping before certificate verification.",
                    "evidence": {
                        "resolver_path": resolver.relative,
                        "resolver_line": _idna_encode_line(resolver),
                        "resolver_call_line": getattr(resolver_call, "lineno", 1),
                        "tls_wrapper": _call_name(tls_call.func),
                        "shared_names": sorted(shared_names),
                    },
                })
    unique = {(item["path"], item["line"], item["evidence"]["resolver_path"]): item for item in findings}
    return list(unique.values()), skipped


def check_python_tls_hostname_consistency(repo_path: Path) -> dict:
    """Find project-local flows that use different IDNA normalization for DNS and TLS."""
    repo = Path(repo_path).resolve()
    findings, skipped = _analyze_project(repo)
    result = {"checked": True, "reason": None, "findings": findings}
    if skipped:
        result["tools_skipped"] = skipped
    return result
