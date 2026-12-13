"""Python call edges from the AST, spike. Resolves what a static read can resolve exactly (calls to names defined in the
same file, to names imported from files in the repo, `module.func()` through an imported module, `self.method()` inside
the class) and lists everything else as unresolved with the reason, never guessing a target. Pure: it is given the
source text; nothing here reads the repository."""

from __future__ import annotations

import ast
import builtins
from collections.abc import Mapping

_BUILTINS = set(dir(builtins))


def _dotted_to_path(dotted: str, modules: Mapping[str, dict]) -> str | None:
    base = dotted.replace(".", "/")
    for candidate in (base + ".py", base + "/__init__.py"):
        if candidate in modules:
            return candidate
    return None


def _absolute(module: str | None, level: int, path: str) -> str | None:
    """The dotted module an import names, resolving relative levels against the importing file's package."""
    if level == 0:
        return module or ""
    package = path.split("/")[:-1]
    if level - 1 > len(package):
        return None
    package = package[: len(package) - (level - 1)]
    return ".".join(package + ([module] if module else []))


def _definitions(source: str | None) -> dict[str, set[str]]:
    """{"func": set(), "Class": {"method", ...}} for the top level of one file."""
    out: dict[str, set[str]] = {}
    if not source:
        return out
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return out
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = set()
        elif isinstance(node, ast.ClassDef):
            out[node.name] = {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return out


def _target(path: str, name: str, defs: dict[str, set[str]]) -> str | None:
    if name not in defs:
        return None
    if defs[name] or name[:1].isupper():                 # a class: calling it runs __init__ when it has one
        return f"{path}::{name}.__init__" if "__init__" in defs[name] else f"{path}::{name}"
    return f"{path}::{name}"


class _Walker(ast.NodeVisitor):
    def __init__(self, path, modules, sources, own_defs):
        self.path, self.modules, self.sources, self.own = path, modules, sources, own_defs
        self.names: dict[str, tuple[str, str]] = {}     # local name -> (file, name) imported from a repo file
        self.aliases: dict[str, str] = {}               # local name -> repo file imported as a module
        self.external: set[str] = set()                 # local names that come from outside the repo
        self.found: list[dict] = []
        self.scope: list[str] = []
        self.klass: list[str] = []
        self.params: list[set[str]] = []

    # -- imports (collected wherever they appear: the spike does not model scopes)
    def visit_Import(self, node):
        for a in node.names:
            local = a.asname or a.name.split(".")[0]
            target = _dotted_to_path(a.name if a.asname else a.name.split(".")[0], self.modules)
            if target:
                self.aliases[local] = target
            else:
                self.external.add(local)

    def visit_ImportFrom(self, node):
        mod = _absolute(node.module, node.level, self.path)
        for a in node.names:
            local = a.asname or a.name
            if mod is None:
                self.external.add(local)
                continue
            as_module = _dotted_to_path(f"{mod}.{a.name}" if mod else a.name, self.modules)
            from_file = _dotted_to_path(mod, self.modules) if mod else None
            if as_module:
                self.aliases[local] = as_module
            elif from_file:
                self.names[local] = (from_file, a.name)
            else:
                self.external.add(local)

    # -- scopes
    def _function(self, node):
        self.scope.append(node.name)
        args = node.args
        self.params.append({a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg] if a})
        self.generic_visit(node)
        self.params.pop()
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _function

    def visit_ClassDef(self, node):
        self.klass.append(node.name)
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()
        self.klass.pop()

    def _caller(self) -> str:
        return ".".join(self.scope) if self.scope else "<module>"

    def _emit(self, node, callee, reason=None):
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
        self.found.append({"caller": self._caller(), "callee": callee, "line": node.lineno, "name": name,
                           "resolved": callee is not None, "reason": reason})

    def _in_file(self, file: str, name: str):
        defs = _definitions(self.sources.get(file))
        return _target(file, name, defs), defs

    def visit_Call(self, node):
        fn = node.func
        if isinstance(fn, ast.Name):
            self._name(node, fn.id)
        elif isinstance(fn, ast.Attribute):
            self._attribute(node, fn)
        else:
            self._emit(node, None, "dynamic callee")
        self.generic_visit(node)

    def _name(self, node, n):
        if any(n in p for p in self.params):
            return self._emit(node, None, "name not defined in this file or imported")
        if n in self.own:
            return self._emit(node, _target(self.path, n, self.own))
        if n in self.names:
            file, original = self.names[n]
            target, _ = self._in_file(file, original)
            return self._emit(node, target, None if target else "imported name not found in its file (re-export or dynamic)")
        if n in self.external:
            return self._emit(node, None, "external library")
        if n in _BUILTINS:
            return
        self._emit(node, None, "name not defined in this file or imported")

    def _attribute(self, node, fn):
        base, attr = fn.value, fn.attr
        if isinstance(base, ast.Name):
            if base.id in ("self", "cls") and self.klass:
                methods = self.own.get(self.klass[-1], set())
                if attr in methods:
                    return self._emit(node, f"{self.path}::{self.klass[-1]}.{attr}")
                return self._emit(node, None, "method not found on class (inherited or dynamic)")
            if base.id in self.aliases:
                target, _ = self._in_file(self.aliases[base.id], attr)
                return self._emit(node, target, None if target else "name not found in that module")
            if base.id in self.external:
                return self._emit(node, None, "external library")
        if isinstance(base, ast.Call) and isinstance(base.func, ast.Name) and base.func.id == "super":
            return self._emit(node, None, "inherited method")
        self._emit(node, None, "receiver type unknown")


def resolve_calls(path: str, source: str, modules: Mapping[str, dict], sources: Mapping[str, str]) -> list[dict]:
    """Every call in one Python file as {"caller","callee","line","resolved","reason"}. `callee` is "file::name" when the
    target is exact, None otherwise (with a `reason`). Builtin calls are left out; a file that does not parse gives []."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    walker = _Walker(path, modules, sources, _definitions(source))
    walker.visit(tree)
    return walker.found
