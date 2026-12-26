"""Rust call-edge extraction: crate/module tree, `use` resolution, impl and trait lookup, declared-type receivers.
Method calls resolve only when the receiver type is pinned by a declaration (annotation, struct literal, constructor
return type, field, `self`, generic bound). Macro bodies are opaque, as they are to the oracle's call enumeration."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, RefsOnlyGraph, source_files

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
    twin: "_Item | None" = None   # a module this item's name hides (`fn search` beside `mod search;`), for references
    atypes: dict | None = None    # trait: associated type name -> line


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
    atypes: dict = field(default_factory=dict)                 # `type Name = ..;` in the impl -> line


_CFG_TRUE = {"unix", "test", "debug_assertions", 'target_os="macos"', 'target_family="unix"', 'target_pointer_width="64"', 'target_arch="aarch64"',
             'target_endian="little"', 'panic="unwind"', 'target_vendor="apple"', 'target_has_atomic="64"', 'target_has_atomic="ptr"'}


# the same build seen on 64-bit Linux: reference edges keep an item a build on either system compiles
_CFG_TRUE_LINUX = (_CFG_TRUE - {'target_os="macos"', 'target_vendor="apple"', 'target_arch="aarch64"'}) | {
    'target_os="linux"', 'target_arch="x86_64"', 'target_env="gnu"', 'target_vendor="unknown"'}


def _cfg_eval(text: str, true: frozenset | set = _CFG_TRUE) -> bool:
    """Evaluate a cfg predicate the way a macOS debug/test build sees it (feature flags are off)."""
    text = text.strip()
    for name, fn in (("any", any), ("all", all)):
        if text.startswith(name + "(") and text.endswith(")"):
            return fn(_cfg_eval(x, true) for x in _split_args(text[len(name) + 1:-1]))
    if text.startswith("not(") and text.endswith(")"):
        return not _cfg_eval(text[4:-1], true)
    flat = text.replace(" ", "")
    if flat.startswith("feature="):
        return True  # the oracle (rust-analyzer lsif) analyses with every feature enabled
    return flat in true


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


def _attrs_active_anywhere(attrs: list[str]) -> bool:
    """Active in a macOS build or a 64-bit Linux build (reference edges: an item that is test or OS code still names
    what it names)."""
    for true in (_CFG_TRUE, _CFG_TRUE_LINUX):
        if all(not (a.strip().startswith("#[cfg(") and a.strip().endswith(")]")) or _cfg_eval(a.strip()[6:-2], true)
               for a in attrs):
            return True
    return False


def _snake(n: str) -> str:
    return n.replace("-", "_")


def extract_rust(repo: Path, graph: CallGraph) -> None:
    ctx = _Ctx(repo, graph)
    ctx.load()
    for crate in ctx.crates:
        if crate.root is not None:
            ctx.walk_module(crate.root)
    ctx.macro_refs()
    ctx.flush_ctors()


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
        self.macros: dict[str, list] = {}      # file -> macro invocations met by the walk, read for references afterwards
        self._mod_items: dict[tuple, _Item] = {}
        self.refs_mode = False                 # True while a reference is resolved: lets member() follow a hidden module
        self.ctor_pending: list = []            # constructor calls, kept as references where no call edge covers them
        self._names: set | None = None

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
        self._index_items(mod, container, src)
        # a `mod x;` and a `fn x` share a name in different namespaces; mod.items keeps one of them (as the call walk always
        # has): the module the other hides is kept as that item's twin, which reference resolution follows
        for name, it in mod.items.items():
            if it.kind != "mod":
                for c in container.children:
                    if c.type == "mod_item":
                        nm = c.child_by_field_name("name")
                        if nm is not None and _t(src, nm) == name:
                            it.twin = self._mod_items.get((mod.rel, c.start_byte))

    def _index_items(self, mod: _Mod, container: Node, src: bytes) -> None:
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
                mod.items[_t(src, nm)] = _Item("struct", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel,
                                               {"fields": fields, "tuple": tuple_struct, "unit": body is None})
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
                methods, atypes = {}, {}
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
                    elif m.type == "associated_type" and m.child_by_field_name("name") is not None:
                        an = m.child_by_field_name("name")
                        atypes[_t(src, an)] = an.start_point[0] + 1
                mod.items[_t(src, nm)] = _Item("trait", _t(src, nm), mod, nm.start_point[0] + 1, n, mod.rel, methods, atypes=atypes)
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
                    mod.items[name] = self._mod_items[(mod.rel, n.start_byte)] = _Item("mod", name, mod, nm.start_point[0] + 1, n, mod.rel, child)
                else:
                    target = self.mod_file(mod, name, n, src)
                    if target is not None:
                        rel = target.relative_to(self.repo).as_posix()
                        cdir = target.parent if target.name == "mod.rs" else target.parent / target.stem
                        child = self.load_module(mod.crate, mod.path + (name,), rel, cdir, mod, None)
                        mod.items[name] = self._mod_items[(mod.rel, n.start_byte)] = _Item("mod", name, mod, nm.start_point[0] + 1, n, mod.rel, child)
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
            elif m.type == "type_item" and m.child_by_field_name("name") is not None:
                an = m.child_by_field_name("name")
                imp.atypes[_t(src, an)] = an.start_point[0] + 1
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
        if depth > (16 if self.refs_mode else 8):     # references: deeper, the call graph keeps its own limit
            return None
        seen = seen if seen is not None else set()
        key = (id(mod), name)
        if key in seen:
            return None
        seen.add(key)
        if self.refs_mode:
            # references: `seen` guards only the names being looked up now (a cycle), so a second path through the
            # same module (`crate::flags::X` re-exported as `crate::flags::lowargs::X`) still resolves; the call graph
            # keeps its first-visit-wins guard
            try:
                return self._lookup(mod, name, depth, seen)
            finally:
                seen.discard(key)
        return self._lookup(mod, name, depth, seen)

    def _lookup(self, mod: _Mod, name: str, depth: int, seen):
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
        if container.kind != "mod" and self.refs_mode and container.twin is not None:
            container = container.twin
        if container.kind == "mod":
            return self.lookup(container.extra, name, depth + 1, seen)
        if container.kind == "enum":
            v = container.extra.get(name)
            if v is not None:
                return _Item("variant", name, container.mod, v[0], None, container.rel, container)
        return None

    def resolve_path(self, mod: _Mod, segs: list[str], depth: int = 0, seen=None):
        if not segs or depth > (16 if self.refs_mode else 8):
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

    def item_names(self) -> set:
        if self._names is None:
            names = set()
            for mods in self.mods_by_file.values():
                for m in mods:
                    for nm, it in m.items.items():
                        names.add(nm)
                        if it.kind == "enum":
                            names.update(it.extra)
            self._names = names
        return self._names

    def flush_ctors(self) -> None:
        sites = {(e.caller_file, e.line, getattr(e, "col", None)) for e in self.graph.edges}
        for w, holder, node, it in self.ctor_pending:
            if (w.mod.rel, node.start_point[0] + 1, node.start_point[1]) not in sites:
                w.ref_out(holder, node, it, "value_ref")
        self.ctor_pending = []

    def macro_refs(self, depth: int = 0) -> None:
        """References inside macro arguments. tree-sitter leaves a macro's tokens unparsed; rust-analyzer expands them, so
        its references include the types, variants and paths there. Each file's macro token trees are parsed again as the
        arguments of calls in one synthetic function, at their own byte offsets so every line and column stays the
        file's; an argument list that does not parse as Rust (an item list, `[x; n]`) is left out. Calls found there
        stay out of the call graph, which treats macro bodies as opaque."""
        pending, self.macros = self.macros, {}
        for recs in pending.values():
            by_src: dict[int, list] = {}
            for r in recs:
                by_src.setdefault(id(r[1]), []).append(r)
            for group in by_src.values():
                self.macro_group(group)
        if self.macros and depth < 2:
            self.macro_refs(depth + 1)

    def macro_group(self, recs: list) -> None:
        src = recs[0][1]
        trees, last_end = [], -1
        for r in sorted(recs, key=lambda r: r[2].start_byte):
            tt = next((c for c in reversed(r[2].children) if c.type == "token_tree"), None)
            if tt is None or tt.end_byte - tt.start_byte < 2:
                continue
            s, e = tt.start_byte, tt.end_byte
            if s - 2 <= last_end or b"\n" in src[s - 2:s]:
                continue
            trees.append((s, e, r))
            last_end = e
        if not trees:
            return
        buf = bytearray(b" " * len(src))
        for i, ch in enumerate(src):
            if ch == 10:
                buf[i] = 10
        for s, e, _ in trees:
            buf[s:e] = src[s:e]
            buf[s], buf[e - 1] = 40, 41          # ( )
            buf[s - 2], buf[s - 1] = 59, 95      # ; _
        # `fn _(){` in the blank space before the first tree: `fn` on two adjacent columns, the rest anywhere after
        limit = trees[0][0] - 2
        free = [i for i in range(limit) if src[i] != 10]
        start = next((k for k in range(len(free) - 1) if free[k + 1] == free[k] + 1), None)
        rest = [i for i in free if start is not None and i > free[start] + 2]
        if start is None or len(rest) < 4:
            return
        buf[free[start]], buf[free[start] + 1] = 102, 110      # f n
        for i, ch in zip(rest[:4], b"_(){"):
            buf[i] = ch
        syn = bytes(buf) + b"\n}\n"
        root = _PARSER.parse(syn).root_node
        fn = next((c for c in root.children if c.type == "function_item"), None)
        body = fn.child_by_field_name("body") if fn is not None else None
        calls = {}
        for st in (body.named_children if body is not None else []):
            c = st.named_children[0] if st.type == "expression_statement" and st.named_children else st
            if c.type == "call_expression":
                a = c.child_by_field_name("arguments")
                if a is not None and not c.has_error:
                    calls[a.start_byte] = a
        for s, e, (mod, _src, _n, env, holder, self_item, generics) in trees:
            args = calls.get(s)
            if args is None or args.end_byte != e:
                continue
            w = _Walker(self, mod, syn)
            scope = env.child()
            for nm in w.bound_names(args):
                scope.vars[nm] = None
            w.ref_tree(args, scope, holder, self_item, generics)

    # ---------- walk ----------
    def walk_module(self, mod: _Mod, done=None) -> None:
        done = done if done is not None else set()
        if id(mod) in done:
            return
        done.add(id(mod))
        w = _Walker(self, mod)
        container = mod.root
        pending: list[str] = []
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
                elif it is not None and it.twin is not None and it.twin.node is not None and it.twin.node.start_byte == n.start_byte:
                    # a module the call walk never reached (its name is hidden by a same-named fn): its references only
                    real = self.graph
                    self.graph = RefsOnlyGraph(real)
                    try:
                        self.walk_module(it.twin.extra, done)
                    finally:
                        self.graph = real
            elif t in ("const_item", "static_item"):
                v = n.child_by_field_name("value")
                if v is not None:
                    w.visit(v, _Scope(None), "<const>", None, None, {})
            # references in the item's signature, fields and headers (the call walk reads only bodies)
            if t == "attribute_item":
                pending.append(_t(mod.src, n))
            elif t not in ("line_comment", "block_comment"):
                if _attrs_active_anywhere(pending):     # OS-specific code holds references too; `target_pointer_width="32"` code does not compile here
                    w.item_refs(n)
                pending = []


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
    def __init__(self, ctx: _Ctx, mod: _Mod, src: bytes | None = None):
        self.ctx = ctx
        self.mod = mod
        self.src = mod.src if src is None else src
        self.skip = 0          # > 0 inside a subtree that holds no references of its own (attributes, `use`, macro tokens)
        self.block_decls: dict[int, bool] = {}
        self.block_views: dict[tuple, _Mod] = {}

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
        for key in ("type_parameters", "parameters", "return_type"):
            self.ref_tree(node.child_by_field_name(key), _Scope(None), qual, self_item, generics)
        for c in node.children:
            if c.type == "where_clause":
                self.ref_tree(c, _Scope(None), qual, self_item, generics)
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
        if self.skip == 0:
            self.ref_node(n, env, caller, self_item, generics)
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
            if self.skip == 0:
                # the call walk reads only the value: the annotation, the pattern and a `let .. else` block, for references
                for key in ("type", "pattern", "alternative"):
                    self.ref_tree(n.child_by_field_name(key), env, caller, self_item, generics)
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
        opaque = t in _REF_OPAQUE
        if opaque:
            self.skip += 1
        for c in n.children:
            self.visit(c, env, caller, self_item, imp, generics)
        if opaque:
            self.skip -= 1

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

    # ---------- references ----------
    # Types named in signatures, fields, impl headers, bounds, annotations, casts and generic arguments (type_ref); a
    # trait a type implements or a trait extends (inherits); a function, an enum variant or a unit struct used as a value,
    # in an expression or a pattern (value_ref). A call stays the call graph's: its callee is never a reference here.
    def ref_out(self, holder: str, node: Node, tgt, kind: str) -> None:
        if isinstance(tgt, tuple):          # an associated fn from find_assoc: (line, rel, qual, node, impl)
            rel, qual, line = tgt[1], tgt[2], tgt[0]
        elif tgt.kind == "variant":
            rel, qual, line = tgt.rel, f"{tgt.extra.name}::{tgt.name}", tgt.line
        else:
            rel, qual, line = tgt.rel, tgt.name, tgt.line
        seen = self.ctx.__dict__.setdefault("ref_seen", set())
        key = (self.mod.rel, node.start_byte, rel, qual, kind)
        if key in seen:
            return
        seen.add(key)
        self.ctx.graph.ref(RefEdge(self.mod.rel, holder, node.start_point[0] + 1, rel, qual, kind, "resolved", line,
                                   node.start_point[1]))

    def ref_miss(self, name: str) -> None:
        """A name that named no in-repo item: external unless some in-repo item has that name."""
        self.ctx.graph.ref_miss(name not in self.ctx.item_names())

    def ref_tree(self, n: Node | None, env: _Scope, holder: str, self_item, generics) -> None:
        """References in a subtree the call walk does not read (a signature, a field list, a let annotation)."""
        if n is None:
            return
        stack = [n]
        while stack:
            c = stack.pop()
            self.ref_node(c, env, holder, self_item, generics)
            if c.type not in _REF_OPAQUE:
                stack.extend(reversed(c.children))

    def ref_bound(self, n: Node | None, holder: str, self_item, generics, kind: str) -> None:
        """A trait named as a supertrait or as the trait of an impl: `kind` for the trait, type_ref for its arguments."""
        if n is None:
            return
        head = n.child_by_field_name("type") if n.type == "generic_type" else n
        if head is not None and head.type in ("type_identifier", "scoped_type_identifier"):
            self.ref_type_path(head, holder, self_item, generics, kind)
            args = n.child_by_field_name("type_arguments") if n.type == "generic_type" else None
            self.ref_tree(args, _Scope(None), holder, self_item, generics)
        else:
            self.ref_tree(n, _Scope(None), holder, self_item, generics)

    def path_pairs(self, node: Node | None, src: bytes | None = None) -> list:
        """(segment, its name node) for a path; [] for one this resolver does not follow (`<T as Tr>::x`, a macro)."""
        if node is None:
            return []
        src = self.src if src is None else src
        t = node.type
        if t in ("scoped_identifier", "scoped_type_identifier"):
            path, name = node.child_by_field_name("path"), node.child_by_field_name("name")
            if name is None:
                return []
            if path is None:
                return [("::", None), (_t(src, name), name)]     # `::name`: an absolute path
            head = self.path_pairs(path, src)
            return head + [(_t(src, name), name)] if head else []
        if t in ("identifier", "crate", "self", "super", "type_identifier"):
            return [(_t(src, node), node)]
        if t == "generic_type":
            return self.path_pairs(node.child_by_field_name("type"), src)
        return []

    def ref_chain(self, pairs: list, holder: str, self_item, generics, last_kind, call: bool, types_only: bool = False,
                  ctor: bool = False) -> None:
        """A path's segments, left to right: each type segment before the last is a type_ref; the last is `last_kind`
        (None: decided by what it names), or nothing when it is a call's callee."""
        names = [p[0] for p in pairs]
        if names[0] in generics and names[0] != "Self" and len(names) >= 2:
            if len(names) > 2 or not call:
                at = self.generic_atype(names[0], names[1], pairs[1][1], generics)     # `S::Error`, S: Sink
                if at is not None:
                    self.ref_out(holder, pairs[1][1], at, "type_ref")
            return
        if names[0] == "::" or (names[0] in generics and names[0] != "Self" and len(names) > 1):
            return                          # an absolute path (an external crate) or a generic's associated item
        if names[0] == "Self":
            if self_item is None and len(names) >= 2 and (len(names) > 2 or not call):
                at = self.self_atype(None, names[1], pairs[1][1], True)    # `Self::Error` in `impl Tr for &mut M`
                if at is not None:
                    self.ref_out(holder, pairs[1][1], at, "type_ref")
            if self_item is None or len(names) == 1:
                return
            cur, start = self_item, 1
        else:
            cur, start = None, 0
        for i in range(start, len(names)):
            name, node = pairs[i]
            last = i == len(names) - 1
            if cur is None and i == 0:
                if len(names) == 1 and name in generics:
                    return
                nxt = self.ctx.resolve_path(self.mod, [name])
            elif cur is None:
                return
            elif isinstance(cur, _Item) and cur.kind in ("mod", "enum"):
                nxt = self.ctx.member(cur, name, 0)
                if nxt is None and cur.kind == "enum":
                    nxt = self.ctx.find_assoc(cur, name)
            elif isinstance(cur, _Item) and cur.kind in ("struct", "trait", "alias"):
                owner = self.alias_target(cur) if cur.kind == "alias" else cur
                nxt = self.ctx.find_assoc(owner, name) if owner is not None else None
            else:
                return
            if nxt is None and i > 0 and not call and isinstance(cur, _Item) and cur.kind in ("struct", "enum", "trait"):
                nxt = self.self_atype(cur, name, node, i == 1 and names[0] == "Self")
            if nxt is None:
                if i == 0:
                    if name not in ("crate", "self", "super"):
                        self.ref_miss(name)
                    return
                if last and not call:
                    self.ctx.graph.ref_miss(False)
                return
            if not last:
                if isinstance(nxt, _Item) and nxt.kind in ("struct", "enum", "trait", "alias"):
                    self.ref_out(holder, node, nxt, "type_ref")
            elif call:
                if isinstance(nxt, _Item) and (nxt.kind == "variant" or nxt.kind == "struct"):
                    self.ctor_ref(holder, node, nxt, ctor)
            else:
                if types_only and (isinstance(nxt, tuple) and len(nxt) != 3 or isinstance(nxt, _Item) and nxt.kind == "fn"):
                    pass                            # a type position names a type, never a fn of the same name
                elif isinstance(nxt, tuple):
                    self.ref_out(holder, node, nxt, "type_ref" if len(nxt) == 3 else "value_ref")
                elif nxt.kind in ("struct", "enum", "trait", "alias"):
                    self.ref_out(holder, node, nxt, last_kind or "type_ref")
                elif nxt.kind in ("variant", "fn"):
                    self.ref_out(holder, node, nxt, "value_ref")
            cur = nxt

    def ctor_ref(self, holder: str, node: Node, it: _Item, in_macro: bool) -> None:
        """`V(..)` / `S(..)`: building a variant or a tuple struct. It is the call graph's edge where the call graph
        resolved it; where it did not (inside a macro's arguments, or a path its resolver gave up on) it is a value_ref,
        decided once every call edge is known."""
        if in_macro:
            self.ref_out(holder, node, it, "value_ref")
        else:
            self.ctx.ctor_pending.append((self, holder, node, it))

    # ---- associated types: (line, rel, qual) of a `type Name` in a trait or an impl ----
    def trait_atype(self, trait: _Item, name: str, depth: int = 0):
        """`type name` declared by a trait or, failing that, by one of its supertraits."""
        if trait.atypes and name in trait.atypes:
            return (trait.atypes[name], trait.rel, f"{trait.name}::{name}")
        if depth > 3 or trait.node is None:
            return None
        found = []
        bounds = trait.node.child_by_field_name("bounds")
        for b in (bounds.named_children if bounds is not None else []):
            sup = self.bound_trait(b, trait.mod)
            if sup is not None:
                at = self.trait_atype(sup, name, depth + 1)
                if at is not None:
                    found.append(at)
        return found[0] if len(set(found)) == 1 else None

    def bound_trait(self, b: Node, mod: _Mod):
        """The in-repo trait a bound names (`Sink`, `io::Write`, `Matcher<Error = E>`), or None."""
        head = b.child_by_field_name("type") if b.type == "generic_type" else b
        if head is None or head.type not in ("type_identifier", "scoped_type_identifier"):
            return None
        segs = [nm for nm, _n in self.path_pairs(head, self.src if mod is self.mod else mod.src)]
        if not segs or segs[0] == "::":
            return None
        it = self.ctx.resolve_path(mod, segs)
        return it if isinstance(it, _Item) and it.kind == "trait" else None

    def generic_atype(self, gen: str, name: str, node: Node, generics: dict):
        """`G::name` for a type parameter G: the associated type of the one bound trait of G that declares it, looking
        at G's bounds where it is declared and at the `where` clauses around the use."""
        bounds = list(generics.get(gen) or [])
        p = node.parent
        while p is not None:
            for c in p.children:
                if c.type == "where_clause":
                    for wp in c.named_children:
                        left = wp.child_by_field_name("left")
                        if left is not None and left.type == "type_identifier" and _t(self.src, left) == gen:
                            bl = wp.child_by_field_name("bounds")
                            bounds.extend(bl.named_children if bl is not None else [])
            p = p.parent
        found = []
        for b in bounds:
            if b.type == "lifetime":
                continue
            tr = self.bound_trait(b, self.mod)
            if tr is not None:
                at = self.trait_atype(tr, name)
                if at is not None:
                    found.append(at)
        return found[0] if len(set(found)) == 1 else None

    def self_atype(self, owner: _Item, name: str, node: Node, via_self: bool):
        """`Owner::name` / `Self::name` naming an associated type. rust-analyzer resolves it to the trait's declaration
        (`type Err;` in FromStr), not to the impl's `type Err = ..`: so for `Self::` the trait of the impl around the use,
        for a type the trait of the one impl of it that sets `name`."""
        if owner is not None and owner.kind == "trait":
            return self.trait_atype(owner, name)
        if via_self:
            p = node.parent
            while p is not None and p.type != "impl_item":
                p = p.parent
            if p is not None:
                imp = next((i for i in self.ctx.all_impls if i.rel == self.mod.rel and i.node.start_byte == p.start_byte), None)
                if imp is not None:
                    return self.trait_atype(imp.trait_item, name) if imp.trait_item is not None else None
        if owner is None:
            return None
        defs = [imp for imp in self.ctx.impls_of(owner) if name in imp.atypes]
        if len(defs) == 1 and defs[0].trait_item is not None:
            return self.trait_atype(defs[0].trait_item, name)
        return None

    def alias_target(self, it: _Item):
        an = it.node.child_by_field_name("type") if it.node is not None else None
        return self.ctx.resolve_type_item(it.mod, an, it.mod.src) if an is not None else None

    def ref_type_path(self, n: Node, holder: str, self_item, generics, kind: str = "type_ref") -> None:
        pairs = self.path_pairs(n)
        if pairs:
            self.ref_chain(pairs, holder, self_item, generics, kind, False, types_only=True)

    def pattern_role(self, n: Node) -> str:
        """"bind" for a name a pattern binds, "path" for the path a pattern matches (`V(x)`, `S { .. }`), else "expr"."""
        child, p = n, n.parent
        while p is not None:
            pt = p.type
            if pt in _PAT_WRAP:
                child, p = p, p.parent
                continue
            if pt in ("tuple_struct_pattern", "struct_pattern"):
                ty = p.child_by_field_name("type")
                if ty is not None and ty.start_byte == child.start_byte and ty.end_byte == child.end_byte:
                    return "path"
                child, p = p, p.parent
                continue
            if pt == "match_pattern":
                return "expr" if _same(p.child_by_field_name("condition"), child) else "bind"
            if pt == "closure_parameters":
                return "bind"
            if pt in ("let_declaration", "for_expression", "let_condition", "parameter"):
                pat = p.child_by_field_name("pattern")
                return "bind" if pat is not None and pat.start_byte == child.start_byte and pat.end_byte == child.end_byte else "expr"
            return "expr"
        return "expr"

    def ref_node(self, n: Node, env: _Scope, holder: str, self_item, generics) -> None:
        ctx = self.ctx
        if ctx.refs_mode:
            self._ref_node(n, env, holder, self_item, generics)
            return
        ctx.refs_mode = True
        outer = self.mod
        self.mod = self.block_view(n)
        try:
            self._ref_node(n, env, holder, self_item, generics)
        finally:
            ctx.refs_mode = False
            self.mod = outer

    def block_view(self, n: Node) -> _Mod:
        """The module as a name inside n's blocks sees it: `use` items and items (`enum State {..}`) declared in a
        function body or block come first. The call walk does not read them; only reference resolution goes through
        this view."""
        if self.src is not self.mod.src:
            return self.mod                 # a macro's synthetic parse: its record already holds the view
        blocks = []
        p = n.parent
        while p is not None:
            if p.type == "block":
                if p.start_byte not in self.block_decls:
                    kinds = {c.type for c in p.named_children}
                    self.block_decls[p.start_byte] = bool(kinds & _BLOCK_DECLS) and "mod_item" not in kinds
                if self.block_decls[p.start_byte]:
                    blocks.append(p)
            p = p.parent
        if not blocks:
            return self.mod
        key = tuple(b.start_byte for b in blocks)
        view = self.block_views.get(key)
        if view is None:
            m, ctx = self.mod, self.ctx
            items, uses = {}, []
            for b in reversed(blocks):               # outermost first: an inner block's names win
                scratch = _Mod(m.crate, m.path, m.rel, m.dirpath, m.parent, {}, [], [], m.src, m.root)
                n_impls = len(ctx.all_impls)
                ctx._index_items(scratch, b, m.src)
                del ctx.all_impls[n_impls:]           # an impl inside a fn body stays out of the shared index
                items.update(scratch.items)
                uses[:0] = scratch.uses
            merged = dict(m.items)
            merged.update(items)
            view = _Mod(m.crate, m.path, m.rel, m.dirpath, m.parent, merged, uses + m.uses, m.impls, m.src, m.root)
            self.block_views[key] = view
        return view

    def _ref_node(self, n: Node, env: _Scope, holder: str, self_item, generics) -> None:
        t = n.type
        p = n.parent
        pt = p.type if p is not None else ""
        if t == "macro_invocation":
            self.ctx.macros.setdefault(self.mod.rel, []).append((self.mod, self.src, n, env, holder, self_item, generics))
            return
        if t == "type_identifier":
            if pt in ("scoped_type_identifier", "type_parameters"):
                return
            if pt in _DECL_PARENTS and _same(p.child_by_field_name("name"), n):
                return
            if pt == "constrained_type_parameter" and _same(p.child_by_field_name("left"), n):
                return
            name = _t(self.src, n)
            if name == "Self" or name in generics:
                return
            self.ref_chain([(name, n)], holder, self_item, generics, None, False, types_only=True)
            return
        if t == "scoped_type_identifier":
            if pt in ("scoped_type_identifier", "scoped_identifier") and _same(p.child_by_field_name("path"), n):
                return
            self.ref_type_path(n, holder, self_item, generics)
            return
        if t == "scoped_identifier":
            if pt in ("scoped_type_identifier", "scoped_identifier") and _same(p.child_by_field_name("path"), n):
                return
            if pt == "macro_invocation":
                return
            pairs = self.path_pairs(n)
            if pairs:
                self.ref_chain(pairs, holder, self_item, generics, None, self.is_callee(n), ctor=self.src is not self.mod.src)
            return
        if t != "identifier":
            return
        if pt in ("scoped_identifier", "scoped_type_identifier", "macro_invocation", "label", "lifetime",
                  "extern_crate_declaration", "meta_item", "attribute"):
            return
        if pt in _DECL_PARENTS and _same(p.child_by_field_name("name"), n):
            return
        if self.is_callee(n):
            if env.lookup(_t(self.src, n))[0] is False:
                it = self.ctx.lookup(self.mod, _t(self.src, n))
                if it is not None and (it.kind == "variant" or it.kind == "struct"):
                    self.ctor_ref(holder, n, it, self.src is not self.mod.src)
            return
        role = self.pattern_role(n)
        name = _t(self.src, n)
        if role == "bind":
            # a binding, unless the name is a unit variant or unit struct in scope (`Empty => ..`)
            it = self.ctx.lookup(self.mod, name) if name[:1].isupper() else None
            if it is not None and (it.kind == "variant" or it.kind == "struct" and it.extra.get("unit")):
                self.ref_out(holder, n, it, "value_ref")
            return
        if role == "path":
            self.ref_chain([(name, n)], holder, self_item, generics, None, False)
            return
        if pt in ("assignment_expression", "compound_assignment_expr") and _same(p.child_by_field_name("left"), n):
            return                                  # a place (`x = ..`, and a format argument's name `x = ..`)
        found, local = env.lookup(name)
        if found:
            if isinstance(local, tuple) and local and local[0] == "F":
                self.ref_out(holder, n, local[1], "value_ref")       # a nested fn passed as a value
            return
        it = self.ctx.lookup(self.mod, name)
        if it is None:
            self.ref_miss(name)
        elif it.kind in ("fn", "variant") or it.kind == "struct" and (it.extra.get("unit") or it.extra.get("tuple")):
            if not self.bound_by_if_let(n, name):
                self.ref_out(holder, n, it, "value_ref")

    def bound_by_if_let(self, n: Node, name: str) -> bool:
        """`if let Some(x) = ..` / `while let ..` binds x for its body; the call walk's scopes do not carry that binding
        past the condition, so a name it binds is looked for here before it is taken for an item."""
        child, p = n, n.parent
        while p is not None:
            if p.type in ("if_expression", "while_expression"):
                cond = p.child_by_field_name("condition")
                if cond is not None and not (cond.start_byte <= child.start_byte and child.end_byte <= cond.end_byte):
                    stack = [cond]
                    while stack:
                        c = stack.pop()
                        if c.type == "let_condition":
                            pat = c.child_by_field_name("pattern")
                            if pat is not None and name in self.pattern_names(pat):
                                return True
                        elif c.type in ("let_chain", "binary_expression", "parenthesized_expression"):
                            stack.extend(c.named_children)
            if p.type in ("function_item", "closure_expression"):
                return False
            child, p = p, p.parent
        return False

    def bound_names(self, n: Node) -> list[str]:
        """Names a subtree binds (let, closure and match patterns): locals there, not items."""
        out, stack = [], [n]
        while stack:
            c = stack.pop()
            t = c.type
            if t in ("let_declaration", "for_expression", "let_condition", "parameter", "match_arm"):
                pat = c.child_by_field_name("pattern")
                if pat is not None:
                    out.extend(self.pattern_names(pat))
            elif t == "closure_parameters":
                for q in c.named_children:
                    out.extend(self.pattern_names(q.child_by_field_name("pattern") or q if q.type == "parameter" else q))
            stack.extend(c.named_children)
        return out

    def is_callee(self, n: Node) -> bool:
        """The function of a call (`f(..)`, `T::f(..)`, `f::<T>(..)`): the call graph's, not a reference."""
        p = n.parent
        if p is not None and p.type == "generic_function" and _same(p.child_by_field_name("function"), n):
            n, p = p, p.parent
        return p is not None and p.type == "call_expression" and _same(p.child_by_field_name("function"), n)

    def item_refs(self, n: Node) -> None:
        """References in a module-level item outside any function body."""
        self.ctx.refs_mode = True
        try:
            self._item_refs(n)
        finally:
            self.ctx.refs_mode = False

    def _item_refs(self, n: Node) -> None:
        t = n.type
        env = _Scope(None)
        if t in ("struct_item", "union_item", "enum_item", "type_item", "trait_item"):
            nm = n.child_by_field_name("name")
            holder = _t(self.src, nm) if nm is not None else "<module>"
            item = self.mod.items.get(holder)
            gens = _generics_of(self.src, n.child_by_field_name("type_parameters"))
            if t == "trait_item":
                gens["Self"] = []
                bounds = n.child_by_field_name("bounds")
                for b in (bounds.named_children if bounds is not None else []):
                    self.ref_bound(b, holder, item, gens, "inherits")
                for c in n.children:
                    if c.type in ("type_parameters", "where_clause"):
                        self.ref_tree(c, env, holder, item, gens)
                body = n.child_by_field_name("body")
                for m in (body.named_children if body is not None else []):
                    if m.type == "function_item":
                        continue                    # walked by function()
                    if m.type == "function_signature_item":
                        mg = dict(gens)
                        mg.update(_generics_of(self.src, m.child_by_field_name("type_parameters")))
                        mn = m.child_by_field_name("name")
                        mh = f"{holder}::{_t(self.src, mn)}" if mn is not None else holder
                        for key in ("type_parameters", "parameters", "return_type"):
                            self.ref_tree(m.child_by_field_name(key), env, mh, item, mg)
                        for c in m.children:
                            if c.type == "where_clause":
                                self.ref_tree(c, env, mh, item, mg)
                    elif m.type not in _REF_OPAQUE and m.type != "macro_invocation":
                        self.ref_tree(m, env, holder, item, gens)
                return
            for c in n.children:
                if c.type in ("type_parameters", "where_clause"):
                    self.ref_tree(c, env, holder, item, gens)
            for key in ("body", "type"):
                self.ref_tree(n.child_by_field_name(key), env, holder, item, gens)
            return
        if t == "impl_item":
            imp = next((i for i in self.mod.impls if i.node.start_byte == n.start_byte), None)
            gens = dict(imp.generics) if imp is not None else _generics_of(self.src, n.child_by_field_name("type_parameters"))
            self_item = imp.self_item if imp is not None else None
            ty = n.child_by_field_name("type")
            holder = self_item.name if self_item is not None else _t(self.src, ty) if ty is not None else "<impl>"
            self.ref_tree(ty, env, holder, self_item, gens)
            self.ref_bound(n.child_by_field_name("trait"), holder, self_item, gens, "inherits")
            for c in n.children:
                if c.type in ("type_parameters", "where_clause"):
                    self.ref_tree(c, env, holder, self_item, gens)
            body = n.child_by_field_name("body")
            for m in (body.named_children if body is not None else []):
                if m.type in ("type_item", "associated_type", "const_item"):
                    self.ref_tree(m, env, holder, self_item, gens)
            return
        if t in ("const_item", "static_item"):
            nm = n.child_by_field_name("name")
            self.ref_tree(n.child_by_field_name("type"), env, _t(self.src, nm) if nm is not None else "<const>", None, {})
            return
        if t == "macro_invocation" or t == "expression_statement" and n.named_children and n.named_children[0].type == "macro_invocation":
            self.ref_node(n if t == "macro_invocation" else n.named_children[0], env, "<module>", None, {})


def _same(a: Node | None, b: Node | None) -> bool:
    return a is not None and b is not None and a.start_byte == b.start_byte and a.end_byte == b.end_byte and a.type == b.type


def _generics_of(src: bytes, tp: Node | None) -> dict:
    out = {}
    for p in (tp.named_children if tp is not None else []):
        nm = p.child_by_field_name("name") or p.child_by_field_name("left")
        if nm is None and p.type == "type_identifier":
            nm = p
        if nm is not None:
            b = p.child_by_field_name("bounds")
            out[_t(src, nm)] = list(b.named_children) if b is not None else []
    return out


# subtrees whose names are not references: attributes, `use` items (the file-to-file import edges hold those), macro
# definitions, and macro token trees (read apart, by macro_refs, where they parse as Rust)
_BLOCK_DECLS = {"use_declaration", "struct_item", "enum_item", "union_item", "trait_item", "type_item", "const_item",
                "static_item"}
_REF_OPAQUE = {"attribute_item", "inner_attribute_item", "use_declaration", "macro_definition", "token_tree",
               "line_comment", "block_comment"}
_DECL_PARENTS = {"function_item", "function_signature_item", "const_item", "static_item", "mod_item", "enum_variant",
                 "struct_item", "enum_item", "union_item", "trait_item", "type_item", "associated_type", "type_parameter",
                 "optional_type_parameter", "const_parameter", "type_binding", "macro_definition", "field_declaration"}
_PAT_WRAP = {"tuple_pattern", "slice_pattern", "or_pattern", "ref_pattern", "reference_pattern", "mut_pattern",
             "captured_pattern", "field_pattern", "remaining_field_pattern", "range_pattern"}
