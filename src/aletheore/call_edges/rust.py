"""Rust call-edge extraction: crate/module tree, `use` resolution, impl and trait lookup, declared-type receivers.
Method calls resolve only when the receiver type is pinned by a declaration (annotation, struct literal, constructor
return type, field, `self`, generic bound). Macro bodies are opaque, as they are to the oracle's call enumeration."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, source_files

_PARSER = Parser(_g.RUST_LANGUAGE)
_TRANSPARENT = {"Box", "Arc", "Rc", "Cow"}
# Collections: the element type of Vec<T>, [T] and sets, the value type of maps.
_SEQ = {"Vec", "VecDeque", "HashSet", "BTreeSet", "BinaryHeap", "LinkedList", "IndexSet", "SmallVec"}
_MAPS = {"HashMap", "BTreeMap", "IndexMap"}
_V_KEEP = {"iter", "iter_mut", "into_iter", "clone", "to_vec", "values", "values_mut", "rev", "filter", "skip", "take", "cloned",
           "copied", "chain", "by_ref", "as_slice", "as_mut_slice", "drain", "skip_while", "take_while", "peekable", "to_owned"}
_V_ONE = {"first", "last", "get", "get_mut", "next", "pop", "find", "min_by_key", "max_by_key", "nth", "peek", "next_back", "pop_front",
          "pop_back", "first_mut", "last_mut", "min_by", "max_by", "last_mut", "front", "back", "front_mut", "back_mut", "choose"}
_W_KEEP = {"as_ref", "as_mut", "cloned", "copied", "clone", "as_deref", "as_deref_mut", "take", "filter", "or", "or_else"}
_CLOSURE_FIRST = {"map", "filter", "any", "all", "for_each", "find", "position", "filter_map", "flat_map", "take_while", "skip_while",
                  "inspect", "max_by_key", "min_by_key", "find_map", "map_while", "partition", "retain", "sort_by_key", "is_some_and",
                  "and_then", "map_or", "map_or_else", "is_ok_and", "rposition", "sort_unstable_by_key", "dedup_by_key", "binary_search_by_key"}
_STD_METHODS = {"clone", "borrow", "borrow_mut", "as_ref", "as_mut", "deref", "deref_mut", "into", "from", "to_owned", "to_string", "eq", "ne", "cmp",
                "partial_cmp", "fmt", "hash", "drop", "default", "try_into", "try_from", "lock", "get", "iter", "len", "is_empty", "unwrap", "expect", "map"}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Item:
    kind: str                 # fn | struct | enum | trait | variant | mod | alias
    name: str
    mod: "_Mod"
    line: int
    node: Node | None
    rel: str
    extra: object = None      # struct: fields dict; enum: variants dict; trait: methods dict; mod: _Mod


@dataclass
class _Mod:
    crate: "_Crate"
    path: tuple
    rel: str                  # file that holds this module's items
    dirpath: Path             # directory its `mod x;` children live in
    parent: "_Mod | None" = None
    items: dict[str, _Item] = field(default_factory=dict)
    uses: list[tuple] = field(default_factory=list)       # (bound_name | None for glob, segments)
    impls: list = field(default_factory=list)
    src: bytes = b""
    root: Node | None = None


@dataclass
class _Crate:
    name: str
    root_rel: str
    root: "_Mod | None" = None
    deps: dict[str, "_Crate"] = field(default_factory=dict)


@dataclass
class _Impl:
    mod: _Mod
    rel: str
    node: Node
    methods: dict[str, tuple] = field(default_factory=dict)    # name -> (line, fn node)
    trait_node: Node | None = None
    type_node: Node | None = None
    generics: dict[str, list] = field(default_factory=dict)    # type param -> bound nodes
    self_item: "_Item | None" = None
    trait_item: "_Item | None" = None


_CFG_TRUE = {"unix", "test", "debug_assertions", 'target_os="macos"', 'target_family="unix"', 'target_pointer_width="64"', 'target_arch="aarch64"',
             'target_endian="little"', 'panic="unwind"', 'target_vendor="apple"', 'target_has_atomic="64"', 'target_has_atomic="ptr"'}


def _cfg_eval(text: str) -> bool:
    """Evaluate a cfg predicate the way a macOS debug/test build sees it (feature flags are off)."""
    text = text.strip()
    for name, fn in (("any", any), ("all", all)):
        if text.startswith(name + "(") and text.endswith(")"):
            return fn(_cfg_eval(x) for x in _split_args(text[len(name) + 1:-1]))
    if text.startswith("not(") and text.endswith(")"):
        return not _cfg_eval(text[4:-1])
    flat = text.replace(" ", "")
    if flat.startswith("feature="):
        return True  # the oracle (rust-analyzer lsif) analyses with every feature enabled
    return flat in _CFG_TRUE


def _split_args(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur)
    return out


def _attrs_active(attrs: list[str]) -> bool:
    for a in attrs:
        a = a.strip()
        if a.startswith("#[cfg(") and a.endswith(")]"):
            if not _cfg_eval(a[6:-2]):
                return False
    return True


def _snake(n: str) -> str:
    return n.replace("-", "_")


def extract_rust(repo: Path, graph: CallGraph) -> None:
    ctx = _Ctx(repo, graph)
    ctx.load()
    for crate in ctx.crates:
        if crate.root is not None:
            ctx.walk_module(crate.root)


class _Ctx:
    def __init__(self, repo: Path, graph: CallGraph):
        self.repo = repo
        self.graph = graph
        self.crates: list[_Crate] = []
        self.by_name: dict[str, _Crate] = {}
        self.all_impls: list[_Impl] = []
        self.rs_files = {p.relative_to(repo).as_posix(): p for p in source_files(repo, {".rs"})}
        self.mods_by_file: dict[str, list] = {}
        self._impls_for: dict[int, list] | None = None

    # ---------- loading ----------
    def load(self) -> None:
        manifests = sorted(p for p in self.repo.rglob("Cargo.toml") if "target" not in p.relative_to(self.repo).parts and ".git" not in p.parts)
        pkgs = []
        for m in manifests:
            try:
                data = tomllib.loads(m.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                continue
            pkgs.append((m.parent, data))
        lib_crates: dict[str, _Crate] = {}
        for d, data in pkgs:
            pkg = data.get("package") or {}
            name = _snake(pkg.get("name", d.name))
            lib = (data.get("lib") or {})
            lib_path = d / lib.get("path", "src/lib.rs")
            lib_name = _snake(lib.get("name", name))
            roots = []
            if lib_path.exists():
                c = _Crate(lib_name, lib_path.relative_to(self.repo).as_posix())
                lib_crates[lib_name] = c
                roots.append(c)
            bins = [(_snake(b.get("name", name)), d / b["path"]) for b in data.get("bin", []) if "path" in b]
            if (d / "src/main.rs").exists():
                bins.append((name, d / "src/main.rs"))
            for sub in sorted((d / "src/bin").glob("*")) if (d / "src/bin").exists() else []:
                if sub.suffix == ".rs":
                    bins.append((sub.stem, sub))
                elif (sub / "main.rs").exists():
                    bins.append((sub.name, sub / "main.rs"))
            for n, p in bins:
                if p.exists():
                    roots.append(_Crate(n, p.relative_to(self.repo).as_posix()))
            for kind in ("tests", "examples", "benches"):
                dd = d / kind
                if dd.exists():
                    for sub in sorted(dd.glob("*")):
                        if sub.suffix == ".rs":
                            roots.append(_Crate(f"{kind}/{sub.stem}", sub.relative_to(self.repo).as_posix()))
                        elif (sub / "main.rs").exists():
                            roots.append(_Crate(f"{kind}/{sub.name}", (sub / "main.rs").relative_to(self.repo).as_posix()))
            self.crates.extend(roots)
        # a package name resolves to its library crate, for `use name::...` from bins/tests/other packages
        self.by_name = lib_crates
        for c in self.crates:
            c.deps = lib_crates
        for c in list(self.crates):
            p = self.repo / c.root_rel
            if p.exists():
                c.root = self.load_module(c, (), c.root_rel, p.parent, None, None)
        self.build_impl_index()

    def load_module(self, crate: _Crate, path: tuple, rel: str, dirpath: Path, parent, body_node: Node | None) -> _Mod:
        file = self.repo / rel
        if body_node is None:
            try:
                src = file.read_bytes()
            except OSError:
                src = b""
            root = _PARSER.parse(src).root_node
        else:
            parent_src = parent.src
            src, root = parent_src, body_node
        mod = _Mod(crate, path, rel, dirpath, parent, src=src, root=root)
        self.mods_by_file.setdefault(rel, []).append(mod)
        self.index_items(mod, root, src)
        return mod

    def index_items(self, mod: _Mod, container: Node, src: bytes) -> None:
        pending: list[str] = []
        for n in container.children:
            t = n.type
            if t == "attribute_item":
                pending.append(_t(src, n))
                continue
            if t in ("line_comment", "block_comment"):
                continue
            active = _attrs_active(pending)
            pending = []
            if not active:
                continue
            if t in ("const_item", "static_item"):
                nm = n.child_by_field_name("name")
                if nm is not None and _t(src, nm) not in mod.items:
                    mod.items[_t(src, nm)] = _Item("const", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel)
                continue
            if t == "function_item":
                nm = n.child_by_field_name("name")
                mod.items[_t(src, nm)] = _Item("fn", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel)
            elif t in ("struct_item", "union_item"):
                nm = n.child_by_field_name("name")
                fields = {}
                body = n.child_by_field_name("body")
                tuple_struct = body is not None and body.type == "ordered_field_declaration_list"
                if body is not None and body.type == "field_declaration_list":
                    for fd in body.children:
                        if fd.type == "field_declaration":
                            fn_ = fd.child_by_field_name("name")
                            if fn_ is not None:
                                fields[_t(src, fn_)] = fd.child_by_field_name("type")
                elif tuple_struct:
                    for i, ty in enumerate(c for c in body.children if c.is_named and c.type not in ("visibility_modifier", "attribute_item")):
                        fields[str(i)] = ty
                mod.items[_t(src, nm)] = _Item("struct", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel, {"fields": fields, "tuple": tuple_struct})
            elif t == "enum_item":
                nm = n.child_by_field_name("name")
                variants = {}
                body = n.child_by_field_name("body")
                for v in (body.children if body is not None else []):
                    if v.type == "enum_variant":
                        vn = v.child_by_field_name("name")
                        variants[_t(src, vn)] = (vn.start_point[0] + 1, v.child_by_field_name("body") is not None and v.child_by_field_name("body").type == "ordered_field_declaration_list")
                mod.items[_t(src, nm)] = _Item("enum", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel, variants)
            elif t == "trait_item":
                nm = n.child_by_field_name("name")
                methods = {}
                body = n.child_by_field_name("body")
                pend: list[str] = []
                for m in (body.children if body is not None else []):
                    if m.type == "attribute_item":
                        pend.append(_t(src, m))
                        continue
                    act, pend = _attrs_active(pend), []
                    if m.type in ("function_item", "function_signature_item") and act:
                        mn = m.child_by_field_name("name")
                        methods[_t(src, mn)] = (mn.start_point[0] + 1, m)
                mod.items[_t(src, nm)] = _Item("trait", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel, methods)
            elif t == "type_item":
                nm = n.child_by_field_name("name")
                mod.items[_t(src, nm)] = _Item("alias", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel)
            elif t == "mod_item":
                nm = n.child_by_field_name("name")
                name = _t(src, nm)
                body = n.child_by_field_name("body")
                child_dir = mod.dirpath / name
                if body is not None:
                    child = self.load_module(mod.crate, mod.path + (name,), mod.rel, child_dir, mod, body)
                    mod.items[name] = _Item("mod", name, mod, nm.start_point[0] + 1, n, mod.rel, child)
                else:
                    target = self.mod_file(mod, name, n, src)
                    if target is not None:
                        rel = target.relative_to(self.repo).as_posix()
                        cdir = target.parent if target.name == "mod.rs" else target.parent / target.stem
                        child = self.load_module(mod.crate, mod.path + (name,), rel, cdir, mod, None)
                        mod.items[name] = _Item("mod", name, mod, nm.start_point[0] + 1, n, mod.rel, child)
            elif t == "use_declaration":
                self.index_use(mod, n.child_by_field_name("argument"), (), src)
            elif t == "extern_crate_declaration":
                nm = n.child_by_field_name("name")
                al = n.child_by_field_name("alias")
                if nm is not None:
                    mod.uses.append((_t(src, al) if al is not None else _t(src, nm), (_t(src, nm),)))
            elif t == "impl_item":
                self.index_impl(mod, n, src)
            elif t == "mod_item":
                pass

    def mod_file(self, mod: _Mod, name: str, node: Node, src: bytes):
        # #[path = "..."] on the item
        prev = node.prev_sibling
        while prev is not None and prev.type in ("attribute_item", "line_comment", "block_comment"):
            txt = _t(src, prev)
            if txt.startswith("#[path") and '"' in txt:
                p = txt.split('"')[1]
                cand = (self.repo / mod.rel).parent / p
                if cand.exists():
                    return cand
            prev = prev.prev_sibling
        for cand in (mod.dirpath / f"{name}.rs", mod.dirpath / name / "mod.rs"):
            if cand.exists():
                return cand
        return None

    def index_use(self, mod: _Mod, arg: Node | None, prefix: tuple, src: bytes) -> None:
        if arg is None:
            return
        t = arg.type
        if t == "identifier":
            mod.uses.append((_t(src, arg), prefix + (_t(src, arg),)))
        elif t in ("crate", "self", "super"):
            mod.uses.append((_t(src, arg), prefix + (_t(src, arg),)))
        elif t == "scoped_identifier":
            segs = self.path_segments(arg, src)
            mod.uses.append((segs[-1], prefix + tuple(segs)))
        elif t == "use_as_clause":
            segs = self.path_segments(arg.child_by_field_name("path"), src)
            alias = _t(src, arg.child_by_field_name("alias"))
            mod.uses.append((alias, prefix + tuple(segs)))
        elif t == "use_wildcard":
            inner = arg.named_children[0] if arg.named_children else None
            segs = self.path_segments(inner, src) if inner is not None else []
            mod.uses.append((None, prefix + tuple(segs)))
        elif t == "scoped_use_list":
            pn = arg.child_by_field_name("path")
            segs = tuple(self.path_segments(pn, src)) if pn is not None else ()
            lst = arg.child_by_field_name("list")
            for c in (lst.named_children if lst is not None else []):
                if c.type == "self":
                    mod.uses.append((segs[-1] if segs else None, prefix + segs))
                else:
                    self.index_use(mod, c, prefix + segs, src)
        elif t == "use_list":
            for c in arg.named_children:
                self.index_use(mod, c, prefix, src)

    def path_segments(self, node: Node | None, src: bytes) -> list[str]:
        if node is None:
            return []
        if node.type == "scoped_identifier":
            return self.path_segments(node.child_by_field_name("path"), src) + [_t(src, node.child_by_field_name("name"))]
        if node.type in ("identifier", "crate", "self", "super", "type_identifier"):
            return [_t(src, node)]
        if node.type == "generic_type":
            return self.path_segments(node.child_by_field_name("type"), src)
        if node.type == "scoped_type_identifier":
            return self.path_segments(node.child_by_field_name("path"), src) + [_t(src, node.child_by_field_name("name"))]
        return []

    def index_impl(self, mod: _Mod, n: Node, src: bytes) -> None:
        imp = _Impl(mod, mod.rel, n, trait_node=n.child_by_field_name("trait"), type_node=n.child_by_field_name("type"))
        tp = n.child_by_field_name("type_parameters")
        for p in (tp.named_children if tp is not None else []):
            nm = p.child_by_field_name("name")
            if nm is not None:
                b = p.child_by_field_name("bounds")
                imp.generics[_t(src, nm)] = list(b.named_children) if b is not None else []
        body = n.child_by_field_name("body")
        pending: list[str] = []
        for m in (body.children if body is not None else []):
            if m.type == "attribute_item":
                pending.append(_t(src, m))
                continue
            active, pending = _attrs_active(pending), []
            if m.type == "function_item" and active:
                mn = m.child_by_field_name("name")
                imp.methods[_t(src, mn)] = (mn.start_point[0] + 1, m)
        mod.impls.append(imp)
        self.all_impls.append(imp)

    def build_impl_index(self) -> None:
        self._impls_for = {}
        self.trait_impls: dict[int, list] = {}
        for imp in self.all_impls:
            ty = self.resolve_type_item(imp.mod, imp.type_node, imp.mod.src)
            imp.self_item = ty
            if imp.trait_node is not None:
                imp.trait_item = self.resolve_type_item(imp.mod, imp.trait_node, imp.mod.src)
            if ty is not None:
                self._impls_for.setdefault(id(ty), []).append(imp)

    # ---------- name resolution ----------
    def lookup(self, mod: _Mod, name: str, depth: int = 0, seen=None):
        if depth > 8:
            return None
        seen = seen if seen is not None else set()
        key = (id(mod), name)
        if key in seen:
            return None
        seen.add(key)
        it = mod.items.get(name)
        if it is not None:
            return it
        for bound, segs in mod.uses:
            if bound == name:
                r = self.resolve_path(mod, list(segs), depth + 1, seen)
                if r is not None:
                    return r
        for bound, segs in mod.uses:
            if bound is None:
                target = self.resolve_path(mod, list(segs), depth + 1, seen)
                if target is not None:
                    r = self.member(target, name, depth + 1, seen)
                    if r is not None:
                        return r
        return None

    def member(self, container: _Item, name: str, depth: int, seen=None):
        if container.kind == "mod":
            return self.lookup(container.extra, name, depth + 1, seen)
        if container.kind == "enum":
            v = container.extra.get(name)
            if v is not None:
                return _Item("variant", name, container.mod, v[0], None, container.rel, container)
        return None

    def resolve_path(self, mod: _Mod, segs: list[str], depth: int = 0, seen=None):
        if not segs or depth > 8:
            return None
        first, rest = segs[0], segs[1:]
        cur: _Item | None
        if first == "crate":
            cur = _Item("mod", "crate", mod.crate.root, 0, None, mod.crate.root.rel, mod.crate.root)
        elif first == "self":
            cur = _Item("mod", "self", mod, 0, None, mod.rel, mod)
        elif first == "super":
            p = mod.parent or mod
            cur = _Item("mod", "super", p, 0, None, p.rel, p)
            while rest and rest[0] == "super":
                p = p.parent or p
                cur = _Item("mod", "super", p, 0, None, p.rel, p)
                rest = rest[1:]
        else:
            cur = self.lookup(mod, first, depth + 1, seen)
            if cur is None:
                dep = mod.crate.deps.get(_snake(first))
                if dep is not None and dep.root is not None:
                    cur = _Item("mod", first, dep.root, 0, None, dep.root.rel, dep.root)
        for seg in rest:
            if cur is None:
                return None
            cur = self.member(cur, seg, depth + 1, seen)
        return cur

    def resolve_type_item(self, mod: _Mod, node: Node | None, src: bytes, self_item=None, generics=None):
        """Type expression -> in-repo struct/enum/trait item, looking through references and Box/Arc/Rc."""
        if node is None:
            return None
        t = node.type
        if t in ("reference_type", "pointer_type", "abstract_type", "dynamic_type", "bounded_type", "parenthesized_type"):
            inner = node.child_by_field_name("type") or node.child_by_field_name("trait") or (node.named_children[-1] if node.named_children else None)
            return self.resolve_type_item(mod, inner, src, self_item, generics)
        if t == "generic_type":
            base = node.child_by_field_name("type")
            name = _t(src, base) if base is not None and base.type == "type_identifier" else None
            if name in _TRANSPARENT:
                args = node.child_by_field_name("type_arguments")
                first = next((c for c in (args.named_children if args is not None else []) if c.type not in ("lifetime",)), None)
                return self.resolve_type_item(mod, first, src, self_item, generics)
            return self.resolve_type_item(mod, base, src, self_item, generics)
        if t in ("type_identifier", "scoped_type_identifier", "identifier"):
            segs = self.path_segments(node, src)
            if segs == ["Self"]:
                return self_item
            if generics and len(segs) == 1 and segs[0] in generics:
                for b in generics[segs[0]]:
                    r = self.resolve_type_item(mod, b, src, self_item, None)
                    if r is not None and r.kind == "trait":
                        return r
                return None
            it = self.resolve_path(mod, segs)
            if it is not None and it.kind == "alias":
                alias_node = it.node.child_by_field_name("type") if it.node is not None else None
                return self.resolve_type_item(it.mod, alias_node, it.mod.src, self_item, None) if alias_node is not None else None
            return it if it is not None and it.kind in ("struct", "enum", "trait") else None
        return None

    def elem_node(self, node: Node | None, src: bytes):
        """`Vec<T>`, `&[T]`, `[T; N]`, `HashMap<K, V>` -> the node of T (V for a map), else None."""
        while node is not None and node.type in ("reference_type", "parenthesized_type") and node.named_children:
            node = node.child_by_field_name("type") or node.named_children[-1]
        if node is None:
            return None
        if node.type == "array_type":
            return node.child_by_field_name("element")
        if node.type == "generic_type":
            base = node.child_by_field_name("type")
            segs = self.path_segments(base, src) if base is not None else []
            name = segs[-1] if segs else None
            args = [c for c in (node.child_by_field_name("type_arguments").named_children if node.child_by_field_name("type_arguments") is not None else []) if c.type != "lifetime"]
            if name in _SEQ and args:
                return args[0]
            if name in _MAPS and len(args) >= 2:
                return args[1]
        return None

    def typed(self, mod: _Mod, node: Node | None, src: bytes, self_item=None, generics=None):
        """A type node -> ("V", item) for a collection of one in-repo type, ("W", item) for Option/Result, ("T", item), or None."""
        el = self.elem_node(node, src)
        if el is not None:
            it = self.resolve_type_item(mod, el, src, self_item, generics)
            return ("V", it) if it is not None else None
        inner = self.wrapped_inner(mod, node, src, self_item, generics)
        it = self.resolve_type_item(mod, inner if inner is not None else node, src, self_item, generics)
        return ((("W" if inner is not None else "T"), it)) if it is not None else None

    def wrapped_inner(self, mod: _Mod, node: Node | None, src: bytes, self_item=None, generics=None):
        """`Result<T, _>` / `Option<T>` (or an in-repo alias of Result) -> the type node of T, else None."""
        if node is None or node.type != "generic_type":
            return None
        base = node.child_by_field_name("type")
        segs = self.path_segments(base, src) if base is not None else []
        if not segs:
            return None
        name = segs[-1]
        args = node.child_by_field_name("type_arguments")
        first = next((c for c in (args.named_children if args is not None else []) if c.type != "lifetime"), None)
        if name in ("Result", "Option"):
            it = self.resolve_path(mod, segs) if len(segs) == 1 else None
            if it is None or it.kind == "alias":
                if it is not None and it.kind == "alias":
                    an = it.node.child_by_field_name("type") if it.node is not None else None
                    ab = an.child_by_field_name("type") if an is not None and an.type == "generic_type" else None
                    if ab is None or self.path_segments(ab, it.mod.src)[-1:] not in (["Result"], ["Option"]):
                        return None
                return first
        return None

    # ---------- impl lookup ----------
    def impls_of(self, item: _Item) -> list:
        return self._impls_for.get(id(item), [])

    def find_assoc(self, item: _Item, name: str):
        """Associated fn / method `name` on a type or trait -> (line, rel, qual, fn_node, impl_or_None) or None."""
        if item.kind == "trait":
            m = item.extra.get(name)
            return (m[0], item.rel, f"{item.name}::{name}", m[1], None) if m else None
        inherent = [(imp, imp.methods[name]) for imp in self.impls_of(item) if imp.trait_node is None and name in imp.methods]
        if len(inherent) == 1:
            imp, (line, node) = inherent[0]
            return (line, imp.rel, f"{item.name}::{name}", node, imp)
        if len(inherent) > 1:
            return None
        via_trait = [(imp, imp.methods[name]) for imp in self.impls_of(item) if imp.trait_node is not None and name in imp.methods]
        if len(via_trait) == 1:
            imp, (line, node) = via_trait[0]
            return (line, imp.rel, f"{item.name}::{name}", node, imp)
        if len(via_trait) > 1:
            return None
        # default method supplied by an implemented trait
        defaults = []
        for imp in self.impls_of(item):
            if imp.trait_item is not None and name in imp.trait_item.extra:
                defaults.append(imp.trait_item)
        if len(defaults) == 1:
            m = defaults[0].extra[name]
            return (m[0], defaults[0].rel, f"{defaults[0].name}::{name}", m[1], None)
        return None

    # ---------- walk ----------
    def walk_module(self, mod: _Mod, done=None) -> None:
        done = done if done is not None else set()
        if id(mod) in done:
            return
        done.add(id(mod))
        w = _Walker(self, mod)
        container = mod.root
        for n in container.children:
            t = n.type
            if t == "function_item":
                w.function(n, None, None, _t(mod.src, n.child_by_field_name("name")))
            elif t == "impl_item":
                imp = next((i for i in mod.impls if i.node.start_byte == n.start_byte), None)
                if imp is not None:
                    w.impl_block(imp)
            elif t == "trait_item":
                item = mod.items.get(_t(mod.src, n.child_by_field_name("name")))
                body = n.child_by_field_name("body")
                for m in (body.children if body is not None else []):
                    if m.type == "function_item" and item is not None:
                        w.function(m, None, item, f"{item.name}::{_t(mod.src, m.child_by_field_name('name'))}", trait=item)
            elif t == "mod_item":
                it = mod.items.get(_t(mod.src, n.child_by_field_name("name")))
                if it is not None and it.kind == "mod":
                    self.walk_module(it.extra, done)
            elif t in ("const_item", "static_item"):
                v = n.child_by_field_name("value")
                if v is not None:
                    w.visit(v, _Scope(None), "<const>", None, None, {})


class _Scope:
    __slots__ = ("vars", "parent")

    def __init__(self, parent):
        self.vars: dict = {}
        self.parent = parent

    def child(self):
        return _Scope(self)

    def lookup(self, name: str):
        s = self
        while s is not None:
            if name in s.vars:
                return True, s.vars[name]
            s = s.parent
        return False, None


class _Walker:
    def __init__(self, ctx: _Ctx, mod: _Mod):
        self.ctx = ctx
        self.mod = mod
        self.src = mod.src

    def impl_block(self, imp: _Impl) -> None:
        active = {node.start_byte for _, node in imp.methods.values()}
        for m in imp.node.child_by_field_name("body").children if imp.node.child_by_field_name("body") is not None else []:
            if m.type == "function_item" and m.start_byte in active:
                nm = _t(self.src, m.child_by_field_name("name"))
                owner = imp.self_item.name if imp.self_item is not None else _t(self.src, imp.type_node) if imp.type_node is not None else "?"
                self.function(m, imp, imp.self_item, f"{owner}::{nm}")

    def function(self, node: Node, imp: _Impl | None, self_item, qual: str, trait=None) -> None:
        env = _Scope(None)
        generics = dict(imp.generics) if imp is not None else {}
        tp = node.child_by_field_name("type_parameters")
        for p in (tp.named_children if tp is not None else []):
            nm = p.child_by_field_name("name")
            if nm is not None:
                b = p.child_by_field_name("bounds")
                generics[_t(self.src, nm)] = list(b.named_children) if b is not None else []
        params = node.child_by_field_name("parameters")
        for p in (params.children if params is not None else []):
            if p.type == "self_parameter":
                env.vars["self"] = ("T", self_item) if self_item is not None else None
            elif p.type == "parameter":
                pat = p.child_by_field_name("pattern")
                ty = self.ctx.typed(self.mod, p.child_by_field_name("type"), self.src, self_item, generics)
                if pat is not None and pat.type == "identifier":
                    env.vars[_t(self.src, pat)] = ty
                elif pat is not None:
                    for nm in self.pattern_names(pat):
                        env.vars[nm] = None
        body = node.child_by_field_name("body")
        if body is not None:
            self.visit(body, env, qual, self_item, imp, generics)

    def pattern_names(self, pat: Node) -> list[str]:
        out, stack = [], [pat]
        while stack:
            n = stack.pop()
            if n.type == "identifier":
                out.append(_t(self.src, n))
            else:
                stack.extend(n.named_children)
        return out

    # ---------- typing ----------
    def type_of(self, e: Node | None, env: _Scope, self_item, generics, depth: int = 0):
        if e is None or depth > 5:
            return None
        t = e.type
        src = self.src
        if t == "try_expression":
            inner = self.type_of(e.named_children[0] if e.named_children else None, env, self_item, generics, depth + 1)
            return ("T", inner[1]) if inner is not None and inner[0] == "W" else None
        if t in ("parenthesized_expression", "reference_expression", "await_expression", "unary_expression"):
            inner = e.child_by_field_name("value") or e.child_by_field_name("argument") or (e.named_children[-1] if e.named_children else None)
            if t == "unary_expression" and e.child_by_field_name("operator") is not None and _t(src, e.child_by_field_name("operator")) not in ("*",):
                return None
            return self.type_of(inner, env, self_item, generics, depth + 1)
        if t == "identifier":
            found, ty = env.lookup(_t(src, e))
            if found:
                return ty if not (ty and ty[0] == "F") else None
            it = self.ctx.lookup(self.mod, _t(src, e))
            if it is not None and it.kind == "const" and it.node is not None:
                return self.ctx.typed(it.mod, it.node.child_by_field_name("type"), it.mod.src, None, None)
            return None
        if t == "self":
            found, ty = env.lookup("self")
            return ty if found else None
        if t == "struct_expression":
            it = self.ctx.resolve_type_item(self.mod, e.child_by_field_name("name"), src, self_item, generics)
            return ("T", it) if it is not None else None
        if t == "field_expression":
            recv = self.type_of(e.child_by_field_name("value"), env, self_item, generics, depth + 1)
            fld = e.child_by_field_name("field")
            if recv is None or recv[0] != "T" or recv[1].kind != "struct" or fld is None:
                return None
            ty_node = recv[1].extra["fields"].get(_t(src, fld))
            if ty_node is None:
                return None
            return self.ctx.typed(recv[1].mod, ty_node, recv[1].mod.src, recv[1], None)
        if t == "index_expression":
            r = self.type_of(e.named_children[0] if e.named_children else None, env, self_item, generics, depth + 1)
            return ("T", r[1]) if r is not None and r[0] == "V" else None
        if t == "call_expression":
            fn = e.child_by_field_name("function")
            if fn is not None and fn.type == "field_expression":
                mname = _t(src, fn.child_by_field_name("field"))
                r = self.type_of(fn.child_by_field_name("value"), env, self_item, generics, depth + 1) if mname in _V_KEEP | _V_ONE | _W_KEEP | {"enumerate"} else None
                if r is not None and r[0] == "V":
                    if mname == "enumerate":
                        return ("E", r[1])
                    if mname in _V_KEEP:
                        return r
                    if mname in _V_ONE:
                        return ("W", r[1])
                elif r is not None and r[0] == "W" and mname in _W_KEEP:
                    return r
            if fn is not None and fn.type == "field_expression" and _t(src, fn.child_by_field_name("field")) in ("unwrap", "expect", "unwrap_or_default"):
                inner = self.type_of(fn.child_by_field_name("value"), env, self_item, generics, depth + 1)
                if inner is not None and inner[0] == "W":
                    return ("T", inner[1])
            tgt = self.callee(e, env, self_item, generics, depth + 1)
            if tgt is None:
                return None
            if tgt[0] == "struct":
                return ("T", tgt[1])
            if tgt[0] == "variant":
                return ("T", tgt[1].extra) if isinstance(tgt[1].extra, _Item) else None
            fn_node = tgt[3]
            if fn_node is None:
                return None
            ret = fn_node.child_by_field_name("return_type")
            if ret is None:
                return None
            owner = tgt[4]
            ow_mod = owner.mod if owner is not None else self.ctx_mod_for(tgt[1])
            ow_self = owner.self_item if owner is not None else None
            ow_gen = owner.generics if owner is not None else None
            return self.ctx.typed(ow_mod, ret, ow_mod.src, ow_self, ow_gen)
        return None

    def ctx_mod_for(self, rel: str):
        mods = self.ctx.mods_by_file.get(rel)
        return mods[0] if mods else self.mod

    # ---------- call resolution ----------
    def callee(self, call: Node, env: _Scope, self_item, generics, depth: int = 0):
        """-> ("fn"|"method", rel, qual, fn_node, impl, line) | ("struct", item, ...) | ("variant", item) | None"""
        src = self.src
        fn = call.child_by_field_name("function")
        while fn is not None and fn.type in ("generic_function", "parenthesized_expression"):
            fn = fn.child_by_field_name("function") or (fn.named_children[0] if fn.named_children else None)
        if fn is None:
            return None
        if fn.type == "identifier":
            name = _t(src, fn)
            found, local = env.lookup(name)
            if found:
                if isinstance(local, tuple) and local and local[0] == "F":
                    return self.item_target(local[1])
                return None
            it = self.ctx.lookup(self.mod, name)
            return self.item_target(it)
        if fn.type == "scoped_identifier":
            segs = self.ctx.path_segments(fn, src)
            if not segs:
                return None
            prefix, last = segs[:-1], segs[-1]
            if prefix == ["Self"]:
                owner = self_item
            else:
                found, _ = env.lookup(prefix[0]) if prefix else (False, None)
                if found:
                    return None
                owner = self.ctx.resolve_path(self.mod, prefix) if prefix else None
            if owner is None:
                return None
            if owner.kind in ("struct", "enum", "trait"):
                if owner.kind == "enum" and last in owner.extra:
                    v = owner.extra[last]
                    return ("variant", _Item("variant", last, owner.mod, v[0], None, owner.rel, owner))
                a = self.ctx.find_assoc(owner, last)
                return ("fn", a[1], a[2], a[3], a[4], a[0]) if a else None
            if owner.kind == "mod":
                return self.item_target(self.ctx.lookup(owner.extra, last))
            return None
        if fn.type == "field_expression":
            recv = self.type_of(fn.child_by_field_name("value"), env, self_item, generics, depth + 1)
            fld = fn.child_by_field_name("field")
            if recv is None or recv[0] != "T" or fld is None:
                return None
            name = _t(src, fld)
            item = recv[1]
            if name in _STD_METHODS and self.is_wrapped(fn.child_by_field_name("value"), env):
                return None
            a = self.ctx.find_assoc(item, name)
            return ("method", a[1], a[2], a[3], a[4], a[0]) if a else None
        return None

    def is_wrapped(self, e, env) -> bool:
        return False

    def item_target(self, it: _Item | None):
        if it is None:
            return None
        if it.kind == "fn":
            return ("fn", it.rel, it.name, it.node, None, it.line)
        if it.kind == "struct" and it.extra.get("tuple"):
            return ("struct", it)
        if it.kind == "variant":
            return ("variant", it)
        return None

    # ---------- walk ----------
    def visit(self, n: Node, env: _Scope, caller: str, self_item, imp, generics) -> None:
        t = n.type
        src = self.src
        if t in ("block", "match_arm", "if_expression", "while_expression", "for_expression", "closure_expression", "loop_expression", "let_condition"):
            env = env.child()
        if t == "block":
            pend: list[str] = []
            for c in n.children:
                if c.type == "attribute_item":
                    pend.append(_t(src, c))
                    continue
                act, pend = _attrs_active(pend), []
                if c.type == "function_item" and act:
                    nm = c.child_by_field_name("name")
                    env.vars[_t(src, nm)] = ("F", _Item("fn", _t(src, nm), self.mod, nm.start_point[0] + 1, c, self.mod.rel))
        if t == "let_declaration":
            val = n.child_by_field_name("value")
            if val is not None:
                self.visit(val, env, caller, self_item, imp, generics)
            pat = n.child_by_field_name("pattern")
            ty_node = n.child_by_field_name("type")
            ty = None
            if ty_node is not None:
                ty = self.ctx.typed(self.mod, ty_node, src, self_item, generics)
            elif val is not None:
                ty = self.type_of(val, env, self_item, generics)
            if pat is not None and pat.type == "identifier":
                env.vars[_t(src, pat)] = ty
            elif pat is not None:
                for nm in self.pattern_names(pat):
                    env.vars[nm] = None
            return
        if t == "closure_expression":
            params = n.child_by_field_name("parameters")
            for p in (params.named_children if params is not None else []):
                pat = p.child_by_field_name("pattern") if p.type == "parameter" else p
                ty_node = p.child_by_field_name("type") if p.type == "parameter" else None
                ty = None
                if ty_node is not None:
                    it = self.ctx.resolve_type_item(self.mod, ty_node, src, self_item, generics)
                    ty = ("T", it) if it is not None else None
                if pat is not None:
                    names = self.pattern_names(pat)
                    for nm in names:
                        env.vars[nm] = ty if pat.type == "identifier" else None
            hint = self.ctx.__dict__.get("closure_hints", {}).get(n.start_byte)
            first = (params.named_children[0] if params is not None and params.named_children else None)
            if hint is not None and first is not None and first.type != "parameter":
                inner_p = first.named_children[-1] if first.type == "reference_pattern" and first.named_children else first
                if hint[0] == "E":
                    ids = [x for x in inner_p.named_children if x.type == "identifier"] if inner_p.type == "tuple_pattern" else []
                    if len(ids) == 2 and len(inner_p.named_children) == 2:
                        env.vars[_t(src, ids[1])] = ("T", hint[1])
                elif inner_p.type == "identifier":
                    env.vars[_t(src, inner_p)] = ("T", hint[1])
        if t in ("for_expression", "let_condition", "match_arm"):
            pat = n.child_by_field_name("pattern")
            if pat is not None:
                unwrapped = None
                if t == "let_condition" and pat.type == "tuple_struct_pattern":
                    ctor = pat.child_by_field_name("type")
                    inner_pats = [c for c in pat.named_children if c.type == "identifier" and c.start_byte != (ctor.start_byte if ctor is not None else -1)]
                    vt = self.type_of(n.child_by_field_name("value"), env, self_item, generics)
                    if ctor is not None and _t(src, ctor) in ("Some", "Ok") and len(inner_pats) == 1 and vt is not None and vt[0] == "W":
                        unwrapped = (_t(src, inner_pats[0]), ("T", vt[1]))
                for nm in self.pattern_names(pat):
                    env.vars[nm] = None
                if t == "for_expression":
                    vt = self.type_of(n.child_by_field_name("value"), env, self_item, generics)
                    inner_p = pat.named_children[-1] if pat.type == "reference_pattern" and pat.named_children else pat
                    if vt is not None and vt[0] == "V" and inner_p.type == "identifier":
                        env.vars[_t(src, inner_p)] = ("T", vt[1])
                    elif vt is not None and vt[0] == "E" and inner_p.type == "tuple_pattern":
                        ids = [x for x in inner_p.named_children if x.type == "identifier"]
                        if len(ids) == 2 and len(inner_p.named_children) == 2:
                            env.vars[_t(src, ids[1])] = ("T", vt[1])
                if unwrapped is not None:
                    env.vars[unwrapped[0]] = unwrapped[1]
        if t == "call_expression":
            self.one_call(n, env, caller, self_item, generics)
            self.closure_hint(n, env, self_item, generics)
        for c in n.children:
            self.visit(c, env, caller, self_item, imp, generics)

    def closure_hint(self, call: Node, env: _Scope, self_item, generics) -> None:
        """`xs.iter().map(|x| ..)`: the closure's first parameter is the element type of xs."""
        fn = call.child_by_field_name("function")
        if fn is None or fn.type != "field_expression" or _t(self.src, fn.child_by_field_name("field")) not in _CLOSURE_FIRST:
            return
        r = self.type_of(fn.child_by_field_name("value"), env, self_item, generics)
        if r is None or r[0] not in ("V", "W", "E"):
            return
        args = call.child_by_field_name("arguments")
        for a in (args.named_children if args is not None else []):
            if a.type == "closure_expression":
                self.ctx.__dict__.setdefault("closure_hints", {})[a.start_byte] = (r[0], r[1])

    def one_call(self, call: Node, env: _Scope, caller: str, self_item, generics) -> None:
        g = self.ctx.graph
        g.call_sites += 1
        tgt = self.callee(call, env, self_item, generics)
        if tgt is None:
            g.miss(self.is_external(call, env))
            return
        fn = call.child_by_field_name("function")
        while fn is not None and fn.type in ("generic_function", "parenthesized_expression"):
            fn = fn.child_by_field_name("function") or (fn.named_children[0] if fn.named_children else None)
        name_n = fn if fn.type == "identifier" else fn.child_by_field_name("field") if fn.type == "field_expression" else fn.child_by_field_name("name")
        if name_n is None:
            g.unresolved += 1
            return
        if tgt[0] in ("fn", "method"):
            g.add(CallEdge(self.mod.rel, caller, name_n.start_point[0] + 1, tgt[1], tgt[2], "resolved", tgt[5], name_n.start_point[1]))
        elif tgt[0] == "struct":
            it = tgt[1]
            g.add(CallEdge(self.mod.rel, caller, name_n.start_point[0] + 1, it.rel, it.name, "resolved", it.line, name_n.start_point[1]))
        elif tgt[0] == "variant":
            it = tgt[1]
            g.add(CallEdge(self.mod.rel, caller, name_n.start_point[0] + 1, it.rel, f"{it.extra.name}::{it.name}", "resolved", it.line, name_n.start_point[1]))

    def is_external(self, call: Node, env: _Scope) -> bool:
        fn = call.child_by_field_name("function")
        while fn is not None and fn.type in ("generic_function", "parenthesized_expression"):
            fn = fn.child_by_field_name("function") or (fn.named_children[0] if fn.named_children else None)
        if fn is None or fn.type not in ("scoped_identifier", "identifier"):
            return False
        segs = self.ctx.path_segments(fn, self.src)
        if not segs:
            return False
        head = segs[0]
        if env.lookup(head)[0]:
            return False
        if head in ("std", "core", "alloc", "Some", "None", "Ok", "Err", "Box", "Vec", "String", "Option", "Result"):
            return True
        if self.ctx.lookup(self.mod, head) is None and head not in ("crate", "self", "super", "Self") and _snake(head) not in self.mod.crate.deps:
            return len(segs) > 1 and head[0].islower()
        return False
