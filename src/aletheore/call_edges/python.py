"""Python call-edge extraction: scoping + imports + `self`, no name-only guesses."""
from __future__ import annotations

import re

import builtins
from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, source_files

_BUILTINS = set(dir(builtins))
_PARSER = Parser(_g.PY_LANGUAGE)


def _name_line(call: Node) -> int:
    fn = call.child_by_field_name("function")
    if fn is not None and fn.type == "attribute":
        fn = fn.child_by_field_name("attribute")
    return (fn if fn is not None else call).start_point[0] + 1


def _name_col(call: Node) -> int:
    fn = call.child_by_field_name("function")
    if fn is not None and fn.type == "attribute":
        fn = fn.child_by_field_name("attribute")
    return fn.start_point[1] if fn is not None else 0


def _text(source: bytes, node: Node) -> str:
    return source[node.start_byte:node.end_byte].decode(errors="ignore")


_SEQUENCES = {"list", "List", "Sequence", "Iterable", "Iterator", "Collection", "set", "Set", "frozenset", "FrozenSet", "tuple", "Tuple", "deque", "Deque", "MutableSequence", "AbstractSet", "MutableSet", "Generator", "AsyncIterator", "AsyncIterable"}
_CONTAINERS = _SEQUENCES | {"dict", "Dict", "Mapping", "MutableMapping", "Optional", "Union", "Callable", "type", "Type", "ClassVar", "Final", "Annotated", "Literal", "Awaitable", "Coroutine"}


@dataclass
class _Class:
    name: str
    methods: set[str] = field(default_factory=set)
    attrs: dict[str, list[tuple]] = field(default_factory=dict)  # attr -> [("ctor"|"ann", text) | ("unknown",)]
    fn_attrs: dict[str, int] = field(default_factory=dict)   # `self.f = f` where f is a parameter of the method: attr -> line
    enter_self: bool = False        # __enter__/__aenter__ just returns self
    bases: list[str] = field(default_factory=list)   # dotted base expressions as written
    imports: dict[str, tuple] = field(default_factory=dict)  # names bound by imports in the class body itself


@dataclass
class _File:
    rel: str
    source: bytes
    root: Node
    functions: set[str] = field(default_factory=set)       # top-level function names
    classes: dict[str, _Class] = field(default_factory=dict)
    # name -> ("module", relfile) | ("symbol", relfile, name) | ("external",)
    bindings: dict[str, tuple] = field(default_factory=dict)
    assigned: set[str] = field(default_factory=set)         # module-level plain assignments
    conditional_defs: set[str] = field(default_factory=set)  # defs/classes inside if/try at module level
    returns: dict[str, str] = field(default_factory=dict)    # qualified def name -> return annotation text
    lines: dict[str, int] = field(default_factory=dict)     # qualified def name -> 1-based line


def _iter_py_files(repo: Path) -> list[Path]:
    return source_files(repo, {".py"})


def _dotted(source: bytes, node: Node) -> str:
    return _text(source, node).replace(" ", "").replace("\n", "")


def _collect_imports(repo, roots, f: _File, scope: Node, abs_path: Path, into: dict[str, tuple]) -> None:
    source = f.source
    for node in scope.children:
        if node.type == "import_statement":
            for child in node.named_children:
                if child.type == "aliased_import":
                    name = child.child_by_field_name("name")
                    alias = child.child_by_field_name("alias")
                    dotted = _dotted(source, name)
                    target, _ = _g._resolve_python_module(repo, dotted, abs_path, roots)
                    into[_text(source, alias)] = ("module", target) if target else ("external",)
                elif child.type == "dotted_name":
                    dotted = _dotted(source, child)
                    head = dotted.split(".")[0]
                    # `import a.b.c` binds `a`; deeper segments are resolved at the call site.
                    target, _ = _g._resolve_python_module(repo, head, abs_path, roots)
                    into[head] = ("module", target) if target else ("external",)
        elif node.type == "import_from_statement":
            module_node = node.child_by_field_name("module_name")
            if module_node is None:
                continue
            dotted = _dotted(source, module_node)
            target, _ = _g._resolve_python_module(repo, dotted, abs_path, roots)
            if target is not None and any(c.type == "wildcard_import" for c in node.children):
                into["*" + target] = ("star", target)
            names = []
            for child in node.children_by_field_name("name"):
                if child.type == "aliased_import":
                    names.append((_dotted(source, child.child_by_field_name("name")), _text(source, child.child_by_field_name("alias"))))
                else:
                    n = _dotted(source, child)
                    names.append((n, n))
            for name, bound in names:
                if target is None:
                    into[bound] = ("external",)
                    continue
                # `from pkg import mod` may name a submodule rather than a symbol.
                sub, _ = _g._resolve_python_module(repo, f"{dotted}.{name}" if not dotted.endswith(".") else f"{dotted}{name}", abs_path, roots)
                into[bound] = ("symbol", target, name, sub)


def _param_annotations(func: Node, source: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    params = func.child_by_field_name("parameters")
    for p in (params.named_children if params is not None else []):
        if p.type in ("typed_parameter", "typed_default_parameter"):
            ident = next((c for c in p.named_children if c.type == "identifier"), None)
            ann = p.child_by_field_name("type")
            if ident is not None and ann is not None:
                out[_text(source, ident)] = _text(source, ann)
    return out


def _scan_method_attrs(source: bytes, method: Node, cls: "_Class") -> None:
    params = method.child_by_field_name("parameters")
    if params is None or not params.named_children:
        return
    p0 = params.named_children[0]
    first = _text(source, p0 if p0.type == "identifier" else (next((c for c in p0.named_children if c.type == "identifier"), p0)))
    name = _text(source, method.child_by_field_name("name"))
    ann = _param_annotations(method, source)
    # parameters with no default and no `type[...]` annotation: what a caller hands in is a plain callable, not a class
    param_names = set()
    for x in params.named_children[1:]:
        if x.type == "identifier":
            param_names.add(_text(source, x))
        elif x.type == "typed_parameter":
            ann_t = x.child_by_field_name("type")
            if ann_t is not None and not re.search(r"\b[Tt]ype\b", _text(source, ann_t)):
                param_names.add(_text(source, next((c for c in x.named_children if c.type == "identifier"), x)))
    body = method.child_by_field_name("body")
    if body is None:
        return
    if name in ("__enter__", "__aenter__"):
        returns = []
        stack = list(body.children)
        while stack:
            n = stack.pop()
            if n.type in ("function_definition", "class_definition", "lambda"):
                continue
            if n.type == "return_statement":
                returns.append(_text(source, n).strip())
            stack.extend(n.children)
        cls.enter_self = bool(returns) and all(r == f"return {first}" for r in returns)
    stack = list(body.children)
    while stack:
        n = stack.pop()
        if n.type in ("function_definition", "class_definition", "lambda"):
            continue
        if n.type == "assignment":
            left = n.child_by_field_name("left")
            right = n.child_by_field_name("right")
            if left is not None and left.type == "attribute" and left.child_by_field_name("object") is not None and left.child_by_field_name("object").type == "identifier" and _text(source, left.child_by_field_name("object")) == first:
                attr = _text(source, left.child_by_field_name("attribute"))
                declared = n.child_by_field_name("type")
                if right is not None and right.type == "identifier" and _text(source, right) in param_names and name == "__init__":
                    cls.fn_attrs.setdefault(attr, left.start_point[0] + 1)
                if declared is not None:
                    cls.attrs.setdefault(attr, []).append(("ann", _text(source, declared)))
                elif right is None:
                    pass
                elif right.type == "none" or (right.type == "identifier" and _text(source, right) == "None"):
                    pass
                elif right.type == "call" and right.child_by_field_name("function") is not None and right.child_by_field_name("function").type in ("identifier", "attribute"):
                    cls.attrs.setdefault(attr, []).append(("ctor", _dotted(source, right.child_by_field_name("function"))))
                elif right.type == "identifier" and _text(source, right) in ann:
                    cls.attrs.setdefault(attr, []).append(("ann", ann[_text(source, right)]))
                else:
                    cls.attrs.setdefault(attr, []).append(("unknown",))
        elif n.type == "augmented_assignment":
            pass
        stack.extend(n.children)


def _index_file(repo, roots, abs_path: Path) -> _File | None:
    try:
        source = abs_path.read_bytes()
    except OSError:
        return None
    root = _PARSER.parse(source).root_node
    f = _File(rel=abs_path.relative_to(repo).as_posix(), source=source, root=root)
    _collect_imports(repo, roots, f, root, abs_path, f.bindings)
    for node in root.children:
        target = node
        if node.type == "decorated_definition":
            target = node.child_by_field_name("definition") or node
        if target.type == "function_definition":
            fname = _text(source, target.child_by_field_name("name"))
            f.functions.add(fname)
            f.lines[fname] = target.start_point[0] + 1
            rt = target.child_by_field_name("return_type")
            if rt is not None:
                f.returns[fname] = _text(source, rt)
        elif target.type == "class_definition":
            name = _text(source, target.child_by_field_name("name"))
            cls = _Class(name)
            f.lines[name] = target.start_point[0] + 1
            supers = target.child_by_field_name("superclasses")
            if supers is not None:
                for arg in supers.named_children:
                    if arg.type in ("identifier", "attribute"):
                        cls.bases.append(_dotted(source, arg))
            body = target.child_by_field_name("body")
            for member in (body.children if body else []):
                m = member
                if m.type == "decorated_definition":
                    m = m.child_by_field_name("definition") or m
                if m.type == "function_definition":
                    mname = _text(source, m.child_by_field_name("name"))
                    cls.methods.add(mname)
                    f.lines[f"{name}.{mname}"] = m.start_point[0] + 1
                    rt = m.child_by_field_name("return_type")
                    if rt is not None:
                        f.returns[f"{name}.{mname}"] = _text(source, rt)
                    _scan_method_attrs(source, m, cls)
                elif m.type == "expression_statement":
                    for c in m.children:
                        if c.type == "assignment" and c.child_by_field_name("type") is not None and c.child_by_field_name("left") is not None and c.child_by_field_name("left").type == "identifier":
                            cls.attrs.setdefault(_text(source, c.child_by_field_name("left")), []).append(("ann", _text(source, c.child_by_field_name("type"))))
            if body is not None:
                _collect_imports(repo, roots, f, body, abs_path, cls.imports)
                for member in body.children:
                    if member.type in ("if_statement", "try_statement"):
                        for block in member.children:
                            inner = block if block.type == "block" else next((c for c in block.children if c.type == "block"), None)
                            if inner is not None:
                                extra: dict[str, tuple] = {}
                                _collect_imports(repo, roots, f, inner, abs_path, extra)
                                for k, v in extra.items():
                                    cls.imports.setdefault(k, v)
            f.classes[name] = cls
        elif node.type == "expression_statement":
            for c in node.children:
                if c.type == "assignment":
                    left = c.child_by_field_name("left")
                    if left is not None and left.type == "identifier":
                        f.assigned.add(_text(source, left))
        elif node.type in ("if_statement", "try_statement"):
            # Conditional imports (`try: import x except ImportError`) still bind names.
            for block in node.children:
                if block.type in ("block", "else_clause", "except_clause", "elif_clause", "finally_clause"):
                    inner = block
                    if block.type != "block":
                        inner = next((c for c in block.children if c.type == "block"), None)
                    if inner is not None:
                        for inner_node in inner.children:
                            d = inner_node.child_by_field_name("definition") if inner_node.type == "decorated_definition" else inner_node
                            if d is not None and d.type in ("function_definition", "class_definition"):
                                f.conditional_defs.add(_text(source, d.child_by_field_name("name")))
                        extra: dict[str, tuple] = {}
                        _collect_imports(repo, roots, f, inner, abs_path, extra)
                        for k, v in extra.items():
                            f.bindings.setdefault(k, v)
    return f


class _Resolver:
    def __init__(self, files: dict[str, _File]):
        self.files = files
        self._member_names: set[str] | None = None

    def member_names(self) -> set[str]:
        """Every name some in-repo class declares as a method or callable attribute: `method` finds nothing else."""
        if self._member_names is None:
            self._member_names = {n for f in self.files.values() for c in f.classes.values() for n in (*c.methods, *c.fn_attrs)}
        return self._member_names

    # --- symbol lookup -------------------------------------------------
    def lookup(self, rel: str, name: str, depth: int = 0):
        """Resolve `name` as seen at module level of `rel`.

        Returns ("function", rel, name) | ("class", rel, name) | ("module", rel) | None.
        """
        f = self.files.get(rel)
        if f is None or depth > 6:
            return None
        if name in f.conditional_defs:
            return None  # defined conditionally (platform/version fallbacks): which one runs is not static
        if name in f.functions:
            return ("function", rel, name)
        if name in f.classes:
            return ("class", rel, name)
        binding = f.bindings.get(name)
        if binding is None:
            if not name.startswith("_"):
                for key, b in f.bindings.items():
                    if b[0] == "star" and b[1] in self.files:
                        hit = self.lookup(b[1], name, depth + 1)
                        if hit is not None:
                            return hit
            if rel.endswith("__init__.py"):
                base = rel[: -len("__init__.py")]
                for cand in (f"{base}{name}.py", f"{base}{name}/__init__.py"):
                    if cand in self.files:
                        return ("module", cand)
            return None
        if binding[0] == "module":
            return ("module", binding[1])
        if binding[0] == "symbol":
            _, target, sym, sub = binding
            hit = self.lookup(target, sym, depth + 1) if target in self.files else None
            if hit is not None:
                return hit
            if sub:
                return ("module", sub)
        return None

    def lookup_binding(self, binding: tuple, depth: int = 0):
        """Resolve one import binding (as `_collect_imports` records it) the way `lookup` resolves a module-level one."""
        if binding[0] == "module":
            return ("module", binding[1]) if binding[1] else None
        if binding[0] == "symbol":
            _, target, sym, sub = binding
            hit = self.lookup(target, sym, depth + 1) if target in self.files else None
            if hit is not None:
                return hit
            if sub:
                return ("module", sub)
        return None

    def is_field(self, rel: str, cls: str, name: str, depth: int = 0) -> bool:
        """True when `cls` or any in-repo base declares `name` as a data attribute (annotation or assignment), so an
        `obj.name` read may be that field rather than a method of the same name further up."""
        f = self.files.get(rel)
        if f is None or depth > 6:
            return False
        c = f.classes.get(cls)
        if c is None:
            return False
        if name in c.attrs:
            return True
        for base in c.bases:
            parts = base.split(".")
            hit = self.lookup(rel, parts[0])
            for part in parts[1:]:
                if hit and hit[0] == "module":
                    hit = self.lookup(hit[1], part)
            if hit and hit[0] == "class" and self.is_field(hit[1], hit[2], name, depth + 1):
                return True
        return False

    def value_method(self, rel: str, cls: str, name: str):
        """`method`, for a member read as a value: None when a class in the hierarchy also declares it as a field."""
        m = self.method(rel, cls, name)
        return None if m is None or self.is_field(rel, cls, name) else m

    def is_variable(self, rel: str, name: str, depth: int = 0) -> bool:
        """True when `name` at module level of `rel` is (through imports) a plain module-level variable, not a definition."""
        f = self.files.get(rel)
        if f is None or depth > 6 or name in f.functions or name in f.classes:
            return False
        if name in f.assigned and name not in f.bindings:
            return True
        b = f.bindings.get(name)
        if b is not None and b[0] == "symbol" and b[1] in self.files:
            return self.is_variable(b[1], b[2], depth + 1)
        return False

    def type_ref(self, rel: str, text: str):
        """Annotation text -> (rel, class) when it names exactly one in-repo class (Optional/| None unwrapped)."""
        t = text.strip().strip("\"'")
        for wrap in ("Optional[", "typing.Optional["):
            if t.startswith(wrap) and t.endswith("]"):
                t = t[len(wrap):-1]
        parts = [x.strip() for x in t.split("|")] if "[" not in t else [t]
        parts = [x for x in parts if x != "None"]
        if len(parts) == 1 and parts[0].endswith("]") and "[" in parts[0]:
            base = parts[0].split("[", 1)[0]
            if base.split(".")[-1] not in _CONTAINERS:
                parts = [base]   # `Result[T]` is a Result
        if len(parts) != 1 or not parts[0] or any(c in parts[0] for c in "[](), "):
            return None
        names = parts[0].strip("\"'").split(".")
        hit = self.lookup(rel, names[0])
        for part in names[1:]:
            if hit and hit[0] == "module":
                hit = self.lookup(hit[1], part)
            else:
                return None
        return (hit[1], hit[2]) if hit and hit[0] == "class" else None

    def elem_ref(self, rel: str, text: str):
        """`list[X]` / `Sequence[X]` / `Iterable[X] | None` ... -> the in-repo class X."""
        t = text.strip().strip("\"'")
        for wrap in ("Optional[", "typing.Optional["):
            if t.startswith(wrap) and t.endswith("]"):
                t = t[len(wrap):-1]
        parts = [x.strip() for x in t.split("|")] if t.count("[") == 0 or t.index("[") > t.find("|") >= 0 else [t]
        parts = [x for x in parts if x != "None"]
        if len(parts) != 1:
            return None
        m = re.fullmatch(r"(?:typing\.|collections\.abc\.)?(\w+)\[(.*)\]", parts[0])
        if not m or m.group(1) not in _SEQUENCES:
            return None
        inner = m.group(2).strip()
        if m.group(1) in ("tuple", "Tuple") and not inner.endswith("..."):
            return None
        inner = inner.split(",")[0].strip()
        return self.type_ref(rel, inner)

    def attr_type(self, rel: str, cls: str, attr: str, depth: int = 0):
        """Class of `self.<attr>` when every assignment agrees on one in-repo class."""
        f = self.files.get(rel)
        c = f.classes.get(cls) if f else None
        if c is None or depth > 5:
            return None
        found = set()
        if attr in c.attrs:
            for desc in c.attrs[attr]:
                if desc[0] == "unknown":
                    return None
                if desc[0] == "ann":
                    ref = self.type_ref(rel, desc[1])
                else:
                    ref = None
                    parts = desc[1].split(".")
                    hit = self.lookup(rel, parts[0])
                    for part in parts[1:]:
                        hit = self.lookup(hit[1], part) if hit and hit[0] == "module" else None
                    if hit and hit[0] == "class":
                        ref = (hit[1], hit[2])
                if ref is None:
                    return None
                found.add(ref)
            return found.pop() if len(found) == 1 else None
        bases = []
        for base in c.bases:
            parts = base.split(".")
            hit = self.lookup(rel, parts[0])
            for part in parts[1:]:
                hit = self.lookup(hit[1], part) if hit and hit[0] == "module" else None
            if hit and hit[0] == "class":
                r = self.attr_type(hit[1], hit[2], attr, depth + 1)
                if r:
                    bases.append(r)
        return bases[0] if len(set(bases)) == 1 else None

    def method(self, rel: str, cls: str, name: str, depth: int = 0):
        """Find `name` on class `cls` of file `rel`, walking in-repo bases. -> (rel, qual) | None"""
        f = self.files.get(rel)
        if f is None or depth > 6:
            return None
        c = f.classes.get(cls)
        if c is None:
            return None
        if name in c.methods:
            return (rel, f"{cls}.{name}")
        if name in c.fn_attrs:
            # `self.function = function` in __init__: calling it runs a callable the constructor was given
            f.lines.setdefault(f"{cls}.{name}", c.fn_attrs[name])
            return (rel, f"{cls}.{name}")
        found = []
        for base in c.bases:
            parts = base.split(".")
            hit = self.lookup(rel, parts[0])
            for part in parts[1:]:
                if hit and hit[0] == "module":
                    hit = self.lookup(hit[1], part)
            if hit and hit[0] == "class":
                m = self.method(hit[1], hit[2], name, depth + 1)
                if m:
                    found.append(m)
        # Multiple bases defining the same name: MRO would decide, so stay silent.
        return found[0] if len(found) == 1 else None


def _own_names(func: Node, source: bytes) -> tuple[set[str], dict[str, list[Node]], dict[str, int], dict[str, Node]]:
    """Names bound inside `func` (params + any binding statement) and its plain `x = Call()` assignments.

    For the module root the same walk records only what rebinds a name at module level (assignments, loop and `with`
    targets, walrus): the module's own imports, functions and classes are what the resolver looks names up in, so they
    must not count as local bindings that hide them."""
    module = func.type == "module"
    bound: set[str] = set()
    assigns: dict[str, list[Node]] = {}
    counts: dict[str, int] = {}
    withs: dict[str, Node] = {}
    params = None if module else func.child_by_field_name("parameters")
    if params is not None:
        for p in params.named_children:
            node = p
            while node is not None and node.type not in ("identifier",):
                if node.type in ("typed_parameter", "default_parameter", "typed_default_parameter", "list_splat_pattern", "dictionary_splat_pattern"):
                    inner = node.child_by_field_name("name") or next((c for c in node.named_children if c.type == "identifier"), None)
                    node = inner
                else:
                    node = None
            if node is not None:
                bound.add(_text(source, node))

    def targets(n: Node):
        if n.type == "identifier":
            bound.add(_text(source, n))
            counts[_text(source, n)] = counts.get(_text(source, n), 0) + 1
        elif n.type in ("pattern_list", "tuple_pattern", "list_pattern", "list_splat_pattern", "parenthesized_expression", "tuple"):
            for c in n.named_children:
                targets(c)

    if module:
        stack = list(func.children)
    else:
        stack = list(func.child_by_field_name("body").children) if func.child_by_field_name("body") else []
    while stack:
        n = stack.pop()
        if module and n.type in ("function_definition", "class_definition", "decorated_definition"):
            continue  # resolved through the module's symbol table; their bodies bind their own names
        if n.type in ("function_definition", "class_definition"):
            nm = n.child_by_field_name("name")
            if nm is not None:
                bound.add(_text(source, nm))
                counts[_text(source, nm)] = counts.get(_text(source, nm), 0) + 1
                withs["def:" + _text(source, nm)] = n
            continue  # their own bodies bind their own names
        if n.type == "decorated_definition":
            d = n.child_by_field_name("definition")
            if d is not None and d.child_by_field_name("name") is not None:
                nm = d.child_by_field_name("name")
                bound.add(_text(source, nm))
                counts[_text(source, nm)] = counts.get(_text(source, nm), 0) + 1
                withs["def:" + _text(source, nm)] = d
            continue
        if n.type == "assignment":
            left = n.child_by_field_name("left")
            if left is not None:
                targets(left)
                if left.type == "identifier":
                    assigns.setdefault(_text(source, left), []).append(n)
        elif n.type in ("augmented_assignment",):
            left = n.child_by_field_name("left")
            if left is not None:
                targets(left)
        elif n.type in ("for_statement", "for_in_clause"):
            left = n.child_by_field_name("left")
            if left is not None:
                targets(left)
                if left.type == "identifier" and n.child_by_field_name("right") is not None:
                    withs["for:" + _text(source, left)] = n.child_by_field_name("right")
        elif n.type == "as_pattern":
            alias = n.child_by_field_name("alias")
            if alias is not None:
                for c in alias.named_children or [alias]:
                    targets(c)
                inner = alias.named_children[0] if alias.named_children else alias
                if inner.type == "identifier" and n.parent is not None and n.parent.type == "with_item" and n.named_children:
                    withs[_text(source, inner)] = n.named_children[0]
        elif n.type in ("global_statement", "nonlocal_statement"):
            for c in n.named_children:
                bound.add(("!" + _text(source, c)))  # marker: not a local binding
        elif n.type == "named_expression":
            nm = n.child_by_field_name("name")
            if nm is not None:
                targets(nm)
        elif n.type in ("import_statement", "import_from_statement") and not module:
            for c in n.named_children:
                if c.type == "aliased_import":
                    a = c.child_by_field_name("alias")
                    if a is not None:
                        bound.add(_text(source, a))
                elif c.type == "dotted_name":
                    bound.add(_text(source, c).split(".")[0])
        stack.extend(n.children)
    return bound, assigns, counts, withs


# Parents whose `name` field binds an identifier (ref_context skips these too)
_NAME_ONLY_PARENTS = frozenset(("keyword_argument", "named_expression", "default_parameter", "typed_default_parameter"))
# Every byte a quoted type expression can hold, quotes and string prefixes included
_TYPE_STRING_BYTES = bytes(sorted(set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.[],| \t\n\r'\"")))
# A name may not be split into two adjacent names (the lookahead): without it `[\w.]*` and the repeated name overlap and a string
# the pattern rejects at its end, such as `responses.user_get_UserResponse[200]`, takes exponential time to fail.
_TYPE_EXPR = re.compile(rb"[A-Za-z_][\w.]*(?![\w.])(?:\s*[\[\],|]\s*|[A-Za-z_][\w.]*(?![\w.])|\.\.\.)*")


def _in_literal(node: Node) -> bool:
    """True when `node` sits inside the brackets of `Literal[...]` (typing.Literal, DF.Literal, ...)."""
    cur = node.parent
    while cur is not None and cur.type not in ("block", "module", "expression_statement", "assignment", "parameters",
                                               "function_definition", "class_definition"):
        head = None
        if cur.type == "subscript":
            head = cur.child_by_field_name("value")
        elif cur.type == "generic_type":
            head = cur.named_children[0] if cur.named_children else None
        if head is not None and head.text is not None and head.text.split(b".")[-1] == b"Literal":
            return True
        cur = cur.parent
    return False


def _lambda_names(params: Node) -> set[str]:
    out = set()
    stack = [params]
    while stack:
        n = stack.pop()
        if n.type == "identifier":
            out.add(n.text.decode(errors="ignore"))
        elif n.type in ("default_parameter", "typed_default_parameter"):
            nm = n.child_by_field_name("name")
            if nm is not None:
                out.add(nm.text.decode(errors="ignore"))
        else:
            stack.extend(n.named_children)
    return out


MODULE_CALLER = "<module>"


def extract_python(repo: Path, graph: CallGraph) -> None:
    roots = _g._python_source_roots(repo)
    files: dict[str, _File] = {}
    for abs_path in _iter_py_files(repo):
        f = _index_file(repo, roots, abs_path)
        if f is not None:
            files[f.rel] = f
    resolver = _Resolver(files)
    for f in files.values():
        _walk_file(f, resolver, graph)


def _walk_file(f: _File, resolver: _Resolver, graph: CallGraph) -> None:
    source = f.source

    # Strings inside an annotation and not inside a call there (the nearest of the two decides), found top down
    # when the walk reaches each annotation, so the many other strings cost nothing.
    annotation_strings: set[tuple[int, int]] = set()

    def visit(node: Node, caller: str | None, cls: str | None, func: Node | None, ctx: dict | None):
        t = node.type
        if t == "type":
            stack = [node]
            while stack:
                n = stack.pop()
                if n.type == "string":
                    annotation_strings.add((n.start_byte, n.end_byte))
                if n.type not in ("call", "argument_list"):
                    stack.extend(n.children)
        if t == "class_definition":
            name = _text(source, node.child_by_field_name("name"))
            qual_cls = name if cls is None else f"{cls}.{name}"
            body = node.child_by_field_name("body")
            for dec_or_child in node.children:
                if dec_or_child == body:
                    continue
                visit(dec_or_child, caller, cls, func, ctx)
            if body is not None:
                for child in body.children:
                    visit(child, caller, qual_cls, None, ctx)
            return
        if t == "function_definition":
            name = _text(source, node.child_by_field_name("name"))
            if cls is not None and func is None:
                qual = f"{cls}.{name}"
            elif caller is not None:
                qual = f"{caller}.{name}"
            else:
                qual = name
            bound, assigns, counts, withs = _own_names(node, source)
            ptypes = _param_annotations(node, source)
            params = node.child_by_field_name("parameters")
            first = None
            if params is not None and params.named_children:
                p0 = params.named_children[0]
                first = _text(source, p0 if p0.type == "identifier" else (p0.child_by_field_name("name") or next((c for c in p0.named_children if c.type == "identifier"), p0)))
            new_ctx = {
                "bound": bound, "assigns": assigns, "counts": counts, "withs": withs, "ptypes": ptypes, "fn": node, "self": first if cls is not None and func is None else (ctx or {}).get("self"),
                "cls": cls if func is None else (ctx or {}).get("cls"), "outer_bound": (ctx or {}).get("bound", set()) | (ctx or {}).get("outer_bound", set()),
                "parent": ctx if func is not None else None,
            }
            # Decorators and default values are evaluated in the enclosing scope.
            body = node.child_by_field_name("body")
            for child in node.children:
                if child == body:
                    continue
                if child.type != "parameters" and child.type != "identifier":
                    visit(child, caller, cls, func, ctx)
            # Calls in a parameter's default value or annotation (`x: int = typer.Option(...)`) happen at definition
            # time; they are recorded under the function so the edge has a caller.
            if params is not None:
                for p_ in params.named_children:
                    for part in p_.children:
                        if part.type in ("identifier", ":", "=", ",", "(", ")"):
                            continue
                        visit(part, qual, cls, node, new_ctx)
            if body is not None:
                for child in body.children:
                    visit(child, qual, cls, node, new_ctx)
            return
        if t == "decorated_definition":
            for child in node.children:
                visit(child, caller, cls, func, ctx)
            return
        if t in ("import_statement", "import_from_statement", "future_import_statement"):
            return
        if t == "identifier" or t == "dotted_name":
            reference(node, caller, cls, func, ctx)
            return
        chain = chain_nodes(node) if t == "attribute" else None
        if chain is not None:
            reference(node, caller, cls, func, ctx, chain)
            return
        if t == "attribute":
            # `f().x`, `a[0].x`: only the object holds names; the attribute is a member of an unknown value
            obj = node.child_by_field_name("object")
            if obj is not None:
                visit(obj, caller, cls, func, ctx)
            return
        if t == "string":
            # Only a string that reads as a type expression can be a forward reference; testing that first spares the
            # ancestor walk for docstrings and messages. A plain byte-set test, not _TYPE_EXPR: that regex backtracks badly on
            # long prose, and string_reference still applies it to the content of the few strings that pass.
            if node.end_byte - node.start_byte <= 512 and not source[node.start_byte:node.end_byte].translate(
                    None, _TYPE_STRING_BYTES) and (node.start_byte, node.end_byte) in annotation_strings:
                string_reference(node, caller, cls, func, ctx)
        if t == "call":
            # Outside any function (module statements, `if __name__ == "__main__"`, decorators, class bodies) the
            # call runs when the module is imported, so the module is the caller.
            _handle_call(node, caller if caller is not None else MODULE_CALLER, ctx)
        for child in node.children:
            visit(child, caller, cls, func, ctx)

    # ---- references (inherits, type_ref, value_ref) -----------------------------------------------------------
    def chain_nodes(node: Node):
        """The identifier nodes of a pure dotted chain (a.b.c), outermost name first, or None."""
        out = []
        cur = node
        while cur.type == "attribute":
            a = cur.child_by_field_name("attribute")
            if a is None:
                return None
            out.append(a)
            cur = cur.child_by_field_name("object")
            if cur is None:
                return None
        if cur.type == "dotted_name":
            out.extend(reversed([c for c in cur.named_children if c.type == "identifier"]))
        elif cur.type == "identifier":
            out.append(cur)
        else:
            return None
        out.reverse()
        return out

    def def_qual(fn_node: Node, caller, cls, func) -> str:
        name = _text(source, fn_node.child_by_field_name("name"))
        if cls is not None and func is None:
            return f"{cls}.{name}"
        return f"{caller}.{name}" if caller is not None else name

    def ref_holder(caller, cls, func) -> str:
        if func is None and cls is not None:
            return cls
        return caller if caller is not None else MODULE_CALLER

    _SKIP = "skip"

    def ref_context(node: Node, head: str, caller, cls, func):
        """(kind, holder override, role) of a reference rooted at `node`, read from its ancestors. role is "value" (emit
        every part), "callee" or "target" (emit only the qualifiers: the last part is called or assigned), or _SKIP."""
        p = node.parent
        if p is None:
            return None, None, _SKIP
        pt = p.type
        # binding and naming positions
        if pt in ("function_definition", "class_definition") and p.child_by_field_name("name") == node:
            return None, None, _SKIP
        if pt in ("parameters", "lambda_parameters", "global_statement", "nonlocal_statement", "as_pattern_target",
                  "keyword_pattern", "type_parameter_list", "aliased_import"):
            return None, None, _SKIP
        if pt == "typed_parameter" and node.type == "identifier":
            return None, None, _SKIP
        if pt in ("default_parameter", "typed_default_parameter") and p.child_by_field_name("name") == node:
            return None, None, _SKIP
        if pt in ("list_splat_pattern", "dictionary_splat_pattern") and p.parent is not None and p.parent.type in ("parameters", "lambda_parameters"):
            return None, None, _SKIP
        if pt == "keyword_argument" and p.child_by_field_name("name") == node:
            return None, None, _SKIP
        if pt == "named_expression" and p.child_by_field_name("name") == node:
            return None, None, _SKIP
        role = "value"
        if pt == "call" and p.child_by_field_name("function") == node:
            role = "callee"
        # assignment / loop targets, through tuple and list patterns
        cur, child = p, node
        while cur is not None and cur.type in ("pattern_list", "tuple_pattern", "list_pattern", "tuple", "list", "parenthesized_expression", "list_splat_pattern"):
            child, cur = cur, cur.parent
        if cur is not None and cur.type in ("assignment", "augmented_assignment", "for_statement", "for_in_clause") and cur.child_by_field_name("left") == child:
            if node.type == "identifier":
                return None, None, _SKIP
            role = "target"
        # kind and holder from the nearest deciding ancestor
        kind, holder = "value_ref", None
        cur, child = p, node
        while cur is not None:
            ct = cur.type
            if ct == "lambda":
                lp = cur.child_by_field_name("parameters")
                if lp is not None and child != lp and head in _lambda_names(lp):
                    return None, None, _SKIP
            elif ct == "case_pattern":
                return None, None, _SKIP
            elif ct == "class_pattern":
                if child.type == "dotted_name" and child == next((c for c in cur.named_children), None):
                    return "type_ref", None, role
                return None, None, _SKIP
            elif ct == "type":
                # the outermost annotation decides the holder: a return annotation belongs to its function
                t = cur
                while t is not None and t.type not in ("function_definition", "block", "module", "expression_statement"):
                    if t.type == "type" and t.parent is not None and t.parent.type == "function_definition" and t.parent.child_by_field_name("return_type") == t:
                        holder = def_qual(t.parent, caller, cls, func)
                        break
                    t = t.parent
                return "type_ref", holder, role
            elif ct == "argument_list":
                owner = cur.parent
                if owner is not None and owner.type == "class_definition":
                    cq = _text(source, owner.child_by_field_name("name"))
                    holder = cq if cls is None else f"{cls}.{cq}"
                    if child.type == "keyword_argument":
                        return "value_ref", holder, role
                    if child == node or (child.type == "subscript" and child.child_by_field_name("value") == node):
                        return "inherits", holder, role
                    return "type_ref", holder, role
                if owner is not None and owner.type == "call":
                    fn = owner.child_by_field_name("function")
                    args = [c for c in cur.named_children if c.type != "comment"]
                    pos = args.index(child) if child in args else -1
                    fname = _text(source, fn) if fn is not None and fn.type in ("identifier", "attribute") else ""
                    if fname in ("isinstance", "issubclass") and pos == 1 and fn.type == "identifier" and fn_unbound(fn, ctx_now[0]):
                        return "type_ref", None, role
                    if fname.split(".")[-1] == "cast" and pos == 0:
                        return "type_ref", None, role
                return "value_ref", None, role
            elif ct == "except_clause":
                return ("type_ref" if child.type != "block" else "value_ref"), None, role
            elif ct == "as_pattern" and cur.child_by_field_name("alias") != child and cur.parent is not None and cur.parent.type == "except_clause":
                return "type_ref", None, role
            elif ct in ("block", "module", "expression_statement", "return_statement", "decorated_definition", "function_definition", "class_definition"):
                break
            child, cur = cur, cur.parent
        return kind, holder, role

    ctx_now = [None, None]
    module_ctx_ref: list = []

    def emit_ref(holder: str, name_node: Node, target, kind: str, confidence: str = "resolved", line: int | None = None, col: int | None = None):
        tf = resolver.files.get(target[0])
        graph.ref(RefEdge(f.rel, holder, line if line is not None else name_node.start_point[0] + 1, target[0], target[1], kind,
                          confidence, tf.lines.get(target[1], 0) if tf else 0, col if col is not None else name_node.start_point[1]))

    def resolve_ref_chain(names: list[str], ctx: dict, cls):
        """[(index of the name, (rel, qual))] for every part of a free dotted chain that names an in-repo definition, and
        a status: "ok" | "external" | "unresolved" | "local" | "none" (a module or variable: not a definition)."""
        head = names[0]
        if head in ctx["bound"] or head in ctx["outer_bound"] or ("!" + head) in ctx["bound"]:
            return [], "local"
        if cls is not None and ctx_now[1] is None:
            c = f.classes.get(cls) if "." not in cls else None
            if c is not None and head in c.imports:
                # imported in the class body (often under `if TYPE_CHECKING:`): that import, not the module's
                hit = resolver.lookup_binding(c.imports[head])
                if hit is None:
                    return [], ("external" if c.imports[head][0] == "external" else "unresolved")
            elif c is not None and (head in c.methods or head in c.attrs):
                return [], "unresolved"   # a class-body name hides a module-level one
            else:
                hit = resolver.lookup(f.rel, head)
        else:
            hit = resolver.lookup(f.rel, head)
        if hit is None:
            if head in _BUILTINS or f.bindings.get(head, ("",))[0] == "external":
                return [], "external"
            return [], ("none" if resolver.is_variable(f.rel, head) or head in f.assigned else "unresolved")
        found = []
        for i, part in enumerate(names[1:], 1):
            if hit[0] == "module":
                nxt = resolver.lookup(hit[1], part)
                if nxt is None:
                    tf = resolver.files.get(hit[1])
                    if tf is not None and resolver.is_variable(hit[1], part):
                        return found, "none"
                    return found, ("unresolved" if found or tf is not None else "external")
                hit = nxt
                continue
            if hit[0] == "class":
                found.append((i - 1, (hit[1], hit[2])))
                m = resolver.value_method(hit[1], hit[2], part)
                if m:
                    found.append((i, m))
                return found, "ok"
            if hit[0] == "function":
                found.append((i - 1, (hit[1], hit[2])))
                return found, "ok"
            return found, "unresolved"
        if hit[0] in ("class", "function"):
            found.append((len(names) - 1, (hit[1], hit[2])))
            return found, "ok"
        return found, "none"

    def local_def(name: str, ctx: dict):
        """The one function or class definition that binds `name` in this function or the nearest enclosing one that
        binds it at all, or None (bound otherwise, or more than once)."""
        c = ctx
        while c is not None:
            if name in c["bound"]:
                if c["counts"].get(name, 0) != 1:
                    return None
                d = c["withs"].get("def:" + name)
                return d if d is not None and d.type in ("function_definition", "class_definition") else None
            c = c.get("parent")
        return None

    def reference(node: Node, caller, cls, func, ctx: dict, nodes=None):
        p = node.parent
        if node.type == "identifier":
            if p is not None:
                pt = p.type
                if pt == "call" and p.child_by_field_name("function") == node:
                    return    # a plain call `f(...)`: the call edge is the usage
                if pt in _NAME_ONLY_PARENTS and p.child_by_field_name("name") == node:
                    return    # `f(key=...)`, `(x := ...)`: a name being bound, never a reference
            nodes = [node]
        else:
            nodes = nodes or chain_nodes(node)
            if not nodes:
                return
        head = _text(source, nodes[0])
        # Most names settle without reading the ancestors: a plain local or builtin, `self.x`, `local.x`. Where the
        # outcome (nothing emitted, nothing counted) cannot depend on the position, stop here; ref_context below is
        # read only where it decides something.
        bound = head in ctx["bound"] or head in ctx["outer_bound"]
        if bound and len(nodes) != 2 and local_def(head, ctx) is None:
            return
        names = [head, *(_text(source, n) for n in nodes[1:])]
        ctx_now[0] = ctx
        ctx_now[1] = func
        early = None
        method = None
        if bound:
            if local_def(head, ctx) is None:
                if len(names) != 2 or names[1] not in resolver.member_names():
                    return
                if head == ctx.get("self"):
                    if not (ctx.get("cls") and "." not in ctx["cls"]):
                        return
                    method = resolver.value_method(f.rel, ctx["cls"], names[1])
                else:
                    ref = type_of(nodes[0], ctx)
                    method = resolver.value_method(ref[0], ref[1], names[1]) if ref else None
                if not method:
                    return
        elif len(names) == 1:
            early = resolve_ref_chain(names, ctx, cls)
            if not early[0] and early[1] in ("none", "local"):
                return
        kind, holder_o, role = ref_context(node, head, caller, cls, func)
        if role == _SKIP:
            return
        holder = holder_o or ref_holder(caller, cls, func)
        last = len(names) - 1
        if role == "callee" and last == 0:
            return            # a plain call: the call edge is the usage
        # `self.m` handed on as a value
        if names[0] == ctx.get("self") and ctx.get("cls") and "." not in ctx["cls"] and len(names) == 2 and role == "value":
            m = method if method is not None else resolver.value_method(f.rel, ctx["cls"], names[1])
            if m:
                emit_ref(holder, nodes[1], m, kind)
            return
        if head in ctx["bound"] or head in ctx["outer_bound"]:
            d = local_def(head, ctx)
            if d is not None and (len(names) > 1 or role == "value"):
                # a function or class defined once in this or an enclosing function's body
                nm = d.child_by_field_name("name")
                graph.ref(RefEdge(f.rel, holder, nodes[0].start_point[0] + 1, f.rel, _text(source, nm),
                                  kind if len(names) == 1 else ("type_ref" if kind == "inherits" else kind), "resolved",
                                  nm.start_point[0] + 1, nodes[0].start_point[1]))
                return
            if len(names) == 2 and role == "value" and head != ctx.get("self"):
                m = method
                if m is None:
                    ref = type_of(nodes[0], ctx)
                    m = resolver.value_method(ref[0], ref[1], names[1]) if ref else None
                if m:
                    emit_ref(holder, nodes[1], m, kind, "inferred")
            return
        found, status = early or resolve_ref_chain(names, ctx, cls)
        if not found and status == "none" and len(names) == 2 and role == "value" and module_ctx_ref:
            # a module-level instance (`registry = Registry()`) whose method is handed on as a value
            mctx = module_ctx_ref[0]
            if mctx["counts"].get(head, 0) == 1 and head not in f.bindings:
                ref = type_of(nodes[0], mctx)
                if ref:
                    m = resolver.value_method(ref[0], ref[1], names[1])
                    if m:
                        emit_ref(holder, nodes[1], m, kind, "inferred")
            return
        if not found:
            if status in ("external", "unresolved"):
                graph.ref_miss(status == "external")
            return
        for i, target in found:
            if i == last and role in ("callee", "target"):
                continue
            k = kind if i == last else ("type_ref" if kind == "inherits" else kind)
            emit_ref(holder, nodes[i], target, k)

    def string_reference(node: Node, caller, cls, func, ctx: dict):
        """Names inside a string annotation (`"Foo"`, `"list[mod.Bar]"`)."""
        ctx_now[0] = ctx
        ctx_now[1] = func
        kind, holder_o, role = ref_context(node, "", caller, cls, func)
        if role == _SKIP or kind != "type_ref":
            return
        holder = holder_o or ref_holder(caller, cls, func)
        content = [c for c in node.children if c.type == "string_content"]
        if len(content) != 1 or any(c.type == "interpolation" for c in node.children):
            return
        c = content[0]
        raw = source[c.start_byte:c.end_byte]
        if _in_literal(node) or not _TYPE_EXPR.fullmatch(raw.strip()):
            return   # `Literal["Income Account"]` holds values, and prose is not a forward reference
        for m in re.finditer(rb"(?<![\w.])[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", raw):
            names = m.group(0).decode().split(".")
            found, status = resolve_ref_chain(names, ctx, cls)
            if not found:
                if status in ("external", "unresolved"):
                    graph.ref_miss(status == "external")
                continue
            # position of each part inside the string
            offsets, pos = [], m.start()
            for part in names:
                offsets.append(pos)
                pos += len(part) + 1
            for i, target in found:
                b = c.start_byte + offsets[i]
                line = source.count(b"\n", 0, b) + 1
                col = b - (source.rfind(b"\n", 0, b) + 1)
                emit_ref(holder, node, target, kind, line=line, col=col)

    def emit(node: Node, caller: str, target, confidence: str):
        tf = resolver.files.get(target[0])
        graph.add(CallEdge(f.rel, caller, _name_line(node), target[0], target[1], confidence, tf.lines.get(target[1], 0) if tf else 0, _name_col(node)))

    def emit_local(node: Node, caller: str, d: Node):
        nm = d.child_by_field_name("name")
        graph.add(CallEdge(f.rel, caller, _name_line(node), f.rel, _text(source, nm), "resolved", nm.start_point[0] + 1, _name_col(node)))

    def class_ctor(rel: str, cname: str):
        # The class's own __init__ if it has one; otherwise the class itself. An inherited
        # __init__ is not named, because the class is what is being instantiated.
        cf = resolver.files.get(rel)
        if cf and cname in cf.classes and "__init__" in cf.classes[cname].methods:
            return (rel, f"{cname}.__init__")
        return (rel, cname)

    def resolve_chain(parts: list[str], ctx: dict):
        """Resolve a dotted expression of names (a.b.c) to a symbol hit at module level, or None."""
        head = parts[0]
        if head in ctx["bound"] or head in ctx["outer_bound"] or ("!" + head) in ctx["bound"]:
            return None
        hit = resolver.lookup(f.rel, head)
        for part in parts[1:]:
            if hit is None:
                return None
            if hit[0] == "module":
                hit = resolver.lookup(hit[1], part)
            elif hit[0] == "class":
                return ("method", hit[1], hit[2], part) if part else None
            else:
                return None
        return hit

    def chain_parts(node: Node):
        parts = []
        cur = node
        while cur.type == "attribute":
            parts.append(_text(source, cur.child_by_field_name("attribute")))
            cur = cur.child_by_field_name("object")
        if cur.type != "identifier":
            return None
        parts.append(_text(source, cur))
        parts.reverse()
        return parts

    def elem_type_of(expr: Node, ctx: dict, depth: int = 0):
        """The in-repo class of the items an iterable expression yields, when its annotation says so."""
        if depth > 4 or expr is None:
            return None
        if expr.type == "identifier":
            n = _text(source, expr)
            if n in ctx["ptypes"] and ctx["counts"].get(n, 0) == 0:
                return resolver.elem_ref(f.rel, ctx["ptypes"][n])
            if ctx["counts"].get(n, 0) == 1 and len(ctx["assigns"].get(n, [])) == 1:
                a = ctx["assigns"][n][0]
                declared = a.child_by_field_name("type")
                if declared is not None:
                    return resolver.elem_ref(f.rel, _text(source, declared))
                return elem_type_of(a.child_by_field_name("right"), ctx, depth + 1)
            return None
        if expr.type == "attribute":
            recv = type_of(expr.child_by_field_name("object"), ctx, depth + 1)
            if recv is None:
                return None
            cf = resolver.files.get(recv[0])
            c = cf.classes.get(recv[1]) if cf else None
            attr = _text(source, expr.child_by_field_name("attribute"))
            descs = c.attrs.get(attr, []) if c else []
            if descs and all(d[0] == "ann" for d in descs):
                refs = {resolver.elem_ref(recv[0], d[1]) for d in descs}
                return refs.pop() if len(refs) == 1 else None
            return None
        if expr.type == "call":
            fn = expr.child_by_field_name("function")
            args = expr.child_by_field_name("arguments")
            if fn is None:
                return None
            if fn.type == "identifier" and _text(source, fn) in ("reversed", "sorted", "list", "tuple", "set", "iter", "frozenset") and fn_unbound(fn, ctx):
                a = args.named_children[0] if args is not None and args.named_children else None
                return elem_type_of(a, ctx, depth + 1) if a is not None else None
            if fn.type in ("identifier", "attribute"):
                parts = chain_parts(fn)
                if parts and (parts[0] in ctx["bound"] or parts[0] in ctx["outer_bound"]):
                    parts = None
                if parts:
                    hit = resolve_chain(parts, ctx)
                    if hit and hit[0] == "function":
                        ret = resolver.files[hit[1]].returns.get(hit[2])
                        return resolver.elem_ref(hit[1], ret) if ret else None
            if fn.type == "attribute":
                recv = type_of(fn.child_by_field_name("object"), ctx, depth + 1)
                if recv:
                    m = resolver.method(recv[0], recv[1], _text(source, fn.child_by_field_name("attribute")))
                    if m:
                        ret = resolver.files[m[0]].returns.get(m[1])
                        return resolver.elem_ref(m[0], ret) if ret else None
        return None

    def fn_unbound(fn: Node, ctx: dict) -> bool:
        n = _text(source, fn)
        return n not in ctx["bound"] and n not in ctx["outer_bound"] and resolver.lookup(f.rel, n) is None

    def type_of(expr: Node, ctx: dict, depth: int = 0):
        """The in-repo class an expression is an instance of, or None. Never guesses."""
        if depth > 4 or expr is None:
            return None
        if expr.type == "identifier":
            n = _text(source, expr)
            if ctx.get("self") == n and ctx.get("cls") and "." not in ctx["cls"] and ctx["cls"] in f.classes:
                return (f.rel, ctx["cls"])
            if n not in ctx["bound"]:
                par = ctx.get("parent")
                while par is not None and n not in par["bound"]:
                    par = par.get("parent")
                if par is not None and par.get("fn") is not ctx.get("fn"):
                    return type_of(expr, par, depth + 1)   # a name from the enclosing function (closure)
                return None
            if ctx["counts"].get(n, 0) == 0 and n in ctx["ptypes"]:
                return resolver.type_ref(f.rel, ctx["ptypes"][n])
            if ctx["counts"].get(n, 0) != 1 or n in ctx["ptypes"]:
                return None
            if "for:" + n in ctx["withs"]:
                return elem_type_of(ctx["withs"]["for:" + n], ctx, depth + 1)
            if n in ctx["withs"]:
                ref = type_of(ctx["withs"][n], ctx, depth + 1)
                if ref:
                    cf = resolver.files.get(ref[0])
                    if cf and ref[1] in cf.classes and cf.classes[ref[1]].enter_self:
                        return ref
                return None
            assigns = ctx["assigns"].get(n, [])
            if len(assigns) == 1:
                declared = assigns[0].child_by_field_name("type")
                if declared is not None:
                    return resolver.type_ref(f.rel, _text(source, declared))
                return type_of(assigns[0].child_by_field_name("right"), ctx, depth + 1)
            return None
        if expr.type == "attribute":
            recv = type_of(expr.child_by_field_name("object"), ctx, depth + 1)
            if recv is None:
                return None
            return resolver.attr_type(recv[0], recv[1], _text(source, expr.child_by_field_name("attribute")))
        if expr.type == "await":
            return type_of(expr.named_children[0], ctx, depth + 1) if expr.named_children else None
        if expr.type == "call":
            fn = expr.child_by_field_name("function")
            if fn is None:
                return None
            if fn.type in ("identifier", "attribute"):
                parts = chain_parts(fn)
                if parts and (parts[0] in ctx["bound"] or parts[0] in ctx["outer_bound"]):
                    parts = None
                if parts:
                    hit = resolve_chain(parts, ctx)
                    if hit and hit[0] == "class":
                        return (hit[1], hit[2])
                    if hit and hit[0] == "function":
                        ret = resolver.files[hit[1]].returns.get(hit[2])
                        return resolver.type_ref(hit[1], ret) if ret else None
            if fn.type == "attribute":
                recv = type_of(fn.child_by_field_name("object"), ctx, depth + 1)
                if recv:
                    m = resolver.method(recv[0], recv[1], _text(source, fn.child_by_field_name("attribute")))
                    if m:
                        ret = resolver.files[m[0]].returns.get(m[1])
                        return resolver.type_ref(m[0], ret) if ret else None
        return None

    def _handle_call(node: Node, caller: str, ctx: dict):
        graph.call_sites += 1
        fn = node.child_by_field_name("function")
        if fn is None:
            graph.unresolved += 1
            return
        if fn.type == "identifier":
            name = _text(source, fn)
            if name in ctx["bound"] or name in ctx["outer_bound"]:
                d = ctx["withs"].get("def:" + name)
                if d is not None and ctx["counts"].get(name, 0) == 1 and name in ctx["bound"]:
                    emit_local(node, caller, d)
                    return
                graph.unresolved += 1
                return
            hit = resolver.lookup(f.rel, name)
            if hit is None:
                if name in _BUILTINS or f.bindings.get(name, ("",))[0] == "external":
                    graph.external += 1
                else:
                    graph.unresolved += 1
                return
            if hit[0] == "function":
                emit(node, caller, (hit[1], hit[2]), "resolved")
            elif hit[0] == "class":
                emit(node, caller, class_ctor(hit[1], hit[2]), "resolved")
            else:
                graph.unresolved += 1
            return
        if fn.type != "attribute":
            graph.unresolved += 1
            return
        attr = _text(source, fn.child_by_field_name("attribute"))
        obj = fn.child_by_field_name("object")
        # self.m() / cls.m()
        if obj.type == "identifier" and ctx.get("self") and _text(source, obj) == ctx["self"] and ctx.get("cls"):
            cls_name = ctx["cls"].split(".")[0] if "." not in ctx["cls"] else None
            if cls_name:
                m = resolver.method(f.rel, cls_name, attr)
                if m:
                    emit(node, caller, m, "resolved")
                    return
            graph.unresolved += 1
            return
        is_super = obj.type == "call" and obj.child_by_field_name("function") is not None and _text(source, obj.child_by_field_name("function")) == "super"
        if obj.type in ("attribute", "call", "await") and not is_super:
            ref = type_of(obj, ctx)
            if ref:
                m = resolver.method(ref[0], ref[1], attr)
                if m:
                    emit(node, caller, m, "inferred")
                    return
            if obj.type != "attribute" or chain_parts(obj) is None or (chain_parts(obj)[0] in ctx["bound"] or chain_parts(obj)[0] == ctx.get("self")):
                graph.unresolved += 1
                return
        # super().m()
        if obj.type == "call" and obj.child_by_field_name("function") is not None and _text(source, obj.child_by_field_name("function")) == "super" and ctx.get("cls"):
            cls_name = ctx["cls"] if "." not in ctx["cls"] else None
            c = f.classes.get(cls_name) if cls_name else None
            if c is not None:
                found = []
                for base in c.bases:
                    parts = base.split(".")
                    h = resolver.lookup(f.rel, parts[0])
                    for part in parts[1:]:
                        if h and h[0] == "module":
                            h = resolver.lookup(h[1], part)
                    if h and h[0] == "class":
                        mm = resolver.method(h[1], h[2], attr)
                        if mm:
                            found.append(mm)
                if len(found) == 1:
                    emit(node, caller, found[0], "resolved")
                    return
            graph.unresolved += 1
            return
        # dotted chain of plain names: mod.f(), mod.Class(), mod.Class.method(), Class.method()
        parts = []
        cur = fn
        while cur.type == "attribute":
            parts.append(_text(source, cur.child_by_field_name("attribute")))
            cur = cur.child_by_field_name("object")
        if cur.type == "identifier":
            parts.append(_text(source, cur))
            parts.reverse()
            head = parts[0]
            if (head in ctx["bound"] or head in ctx["outer_bound"]) and len(parts) >= 2:
                ref = type_of(obj, ctx)
                if ref:
                    m = resolver.method(ref[0], ref[1], attr)
                    if m:
                        emit(node, caller, m, "inferred")
                        return
                graph.unresolved += 1
                return
            if head in ctx["bound"] or head in ctx["outer_bound"]:
                graph.unresolved += 1
                return
            binding = f.bindings.get(head)
            if binding is not None and binding[0] == "external":
                graph.external += 1
                return
            hit = resolve_chain(parts, ctx)
            if hit is None:
                graph.unresolved += 1
                return
            if hit[0] == "function":
                emit(node, caller, (hit[1], hit[2]), "resolved")
            elif hit[0] == "class":
                emit(node, caller, class_ctor(hit[1], hit[2]), "resolved")
            elif hit[0] == "method":
                m = resolver.method(hit[1], hit[2], hit[3])
                if m:
                    emit(node, caller, m, "resolved")
                else:
                    graph.unresolved += 1
            else:
                graph.unresolved += 1
            return
        graph.unresolved += 1

    mod_bound, mod_assigns, mod_counts, mod_withs = _own_names(f.root, source)
    module_ctx = {"bound": mod_bound, "outer_bound": set(), "assigns": mod_assigns, "counts": mod_counts, "withs": mod_withs,
                  "ptypes": {}, "self": None, "cls": None}
    module_ctx_ref.append(module_ctx)
    for child in f.root.children:
        try:
            visit(child, None, None, None, module_ctx)
        except RecursionError:  # a file nested deeper than the walker can follow: keep the edges found so far, count the rest as unresolved
            graph.unresolved += 1
