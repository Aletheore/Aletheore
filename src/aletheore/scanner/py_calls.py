"""Python call edges from the AST, spike. Resolves what a static read can resolve exactly (calls to names defined in the
same file, to names imported from files in the repo, `module.func()` through an imported module, `self.method()` inside
the class) and lists everything else as unresolved with the reason, never guessing a target. Pure: it is given the
source text; nothing here reads the repository."""

from __future__ import annotations

import ast
import builtins
from collections.abc import Mapping

_BUILTINS = set(dir(builtins))


_SUFFIX_CACHE: dict[int, tuple[object, dict[str, list[str]]]] = {}


def _suffix_index(modules: Mapping[str, dict]) -> dict[str, list[str]]:
    """{"a/b.py": [every module path ending in /a/b.py]} so `import a.b` finds src/a/b.py in a src-layout repo."""
    cached = _SUFFIX_CACHE.get(id(modules))
    if cached and cached[0] is modules:
        return cached[1]
    index: dict[str, list[str]] = {}
    for path in modules:
        parts = path.split("/")
        for i in range(len(parts)):
            index.setdefault("/".join(parts[i:]), []).append(path)
    _SUFFIX_CACHE.clear()
    _SUFFIX_CACHE[id(modules)] = (modules, index)
    return index


def _dotted_to_path(dotted: str, modules: Mapping[str, dict]) -> str | None:
    base = dotted.replace(".", "/")
    for candidate in (base + ".py", base + "/__init__.py"):
        if candidate in modules:
            return candidate
    index = _suffix_index(modules)
    for candidate in (base + ".py", base + "/__init__.py"):
        hits = index.get(candidate) or []
        if len(hits) == 1:                                  # a source root above the package (src/, lib/): one match only
            return hits[0]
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


def _collect_import(node, path, modules, names, aliases, external):
    if isinstance(node, ast.Import):
        for a in node.names:
            local = a.asname or a.name.split(".")[0]
            target = _dotted_to_path(a.name if a.asname else a.name.split(".")[0], modules)
            if target:
                aliases[local] = target
            else:
                external.add(local)
        return
    mod = _absolute(node.module, node.level, path)
    for a in node.names:
        local = a.asname or a.name
        if mod is None:
            external.add(local)
            continue
        as_module = _dotted_to_path(f"{mod}.{a.name}" if mod else a.name, modules)
        from_file = _dotted_to_path(mod, modules) if mod else None
        if as_module:
            aliases[local] = as_module
        elif from_file:
            names[local] = (from_file, a.name)
        else:
            external.add(local)


class _Index:
    """Class tables (methods and base classes) for files, parsed on demand, so `self.m()` can find a method a base
    class defines even when the base lives in another file."""

    def __init__(self, modules, sources):
        self.modules, self.sources, self._cache = modules, sources, {}

    def classes(self, path):
        if path in self._cache:
            return self._cache[path]
        info = {"classes": {}, "names": {}, "aliases": {}}
        self._cache[path] = info
        try:
            tree = ast.parse(self.sources.get(path) or "")
        except (SyntaxError, ValueError):
            return info
        ext: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                _collect_import(node, path, self.modules, info["names"], info["aliases"], ext)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                bases = []
                for b in node.bases:
                    if isinstance(b, ast.Name):
                        bases.append((b.id, None))
                    elif isinstance(b, ast.Attribute) and isinstance(b.value, ast.Name):
                        bases.append((b.value.id, b.attr))
                info["classes"][node.name] = ({n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}, bases)
        return info

    def find_method(self, path, klass, method, _seen=None):
        """"file::Class.method" for a method defined on `klass` or inherited from a base this resolver can follow."""
        _seen = _seen or set()
        if (path, klass) in _seen:
            return None
        _seen.add((path, klass))
        info = self.classes(path)
        if klass not in info["classes"]:
            return None
        methods, bases = info["classes"][klass]
        if method in methods:
            return f"{path}::{klass}.{method}"
        for first, attr in bases:
            if attr is None and first in info["classes"]:
                target = (path, first)
            elif attr is None and first in info["names"]:
                target = info["names"][first]
            elif attr is not None and first in info["aliases"]:
                target = (info["aliases"][first], attr)
            else:
                continue
            found = self.find_method(target[0], target[1], method, _seen)
            if found:
                return found
        return None


class _Walker(ast.NodeVisitor):
    def __init__(self, path, modules, sources, own_defs, index):
        self.path, self.modules, self.sources, self.own, self.index = path, modules, sources, own_defs, index
        self.names: dict[str, tuple[str, str]] = {}     # local name -> (file, name) imported from a repo file
        self.aliases: dict[str, str] = {}               # local name -> repo file imported as a module
        self.external: set[str] = set()                 # local names that come from outside the repo
        self.found: list[dict] = []
        self.scope: list[str] = []
        self.klass: list[str] = []
        self.params: list[set[str]] = []

    # -- imports (collected wherever they appear: the spike does not model scopes)
    def visit_Import(self, node):
        _collect_import(node, self.path, self.modules, self.names, self.aliases, self.external)

    def visit_ImportFrom(self, node):
        _collect_import(node, self.path, self.modules, self.names, self.aliases, self.external)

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
                found = self.index.find_method(self.path, self.klass[-1], attr)
                if found:
                    return self._emit(node, found)
                return self._emit(node, None, "method not found on class (inherited or dynamic)")
            if base.id in self.aliases:
                target, _ = self._in_file(self.aliases[base.id], attr)
                return self._emit(node, target, None if target else "name not found in that module")
            if base.id in self.external:
                return self._emit(node, None, "external library")
        if isinstance(base, ast.Call) and isinstance(base.func, ast.Name) and base.func.id == "super":
            return self._emit(node, None, "inherited method")
        self._emit(node, None, "receiver type unknown")


def resolve_calls(path: str, source: str, modules: Mapping[str, dict], sources: Mapping[str, str], index: "_Index | None" = None) -> list[dict]:
    """Every call in one Python file as {"caller","callee","line","resolved","reason"}. `callee` is "file::name" when the
    target is exact, None otherwise (with a `reason`). Builtin calls are left out; a file that does not parse gives []."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    walker = _Walker(path, modules, sources, _definitions(source), index or _Index(modules, {**sources, path: source} if path not in sources else sources))
    walker.visit(tree)
    return walker.found
