"""Go call-edge extraction. Go is statically typed, so receivers are typed from declarations only:
parameters, receivers, composite literals, constructor result types, struct fields, package vars.
A call whose receiver type is not pinned that way is left unresolved."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from tree_sitter import Node, Parser

from ..scanner import graph as _g
from .model import CallEdge, CallGraph, RefEdge, source_files

_PARSER = Parser(_g.GO_LANGUAGE)
_BUILTIN_TYPES = {"any", "bool", "byte", "comparable", "complex64", "complex128", "error", "float32", "float64", "int", "int8",
                  "int16", "int32", "int64", "rune", "string", "uint", "uint8", "uint16", "uint32", "uint64", "uintptr"}
_LT = "\x00T"   # scope key prefix for a block-local type or a type parameter; never read by the call resolution
_NAME_PARENTS = ("parameter_declaration", "variadic_parameter_declaration", "type_parameter_declaration", "const_spec",
                 "var_spec", "field_declaration", "method_elem", "function_declaration", "type_spec", "type_alias")
_BUILTIN_FUNCS = {"append", "cap", "clear", "close", "complex", "copy", "delete", "imag", "len", "make", "max", "min", "new", "panic", "print", "println", "real", "recover"}


def _t(src: bytes, n: Node) -> str:
    return src[n.start_byte:n.end_byte].decode(errors="ignore")


@dataclass
class _Type:
    name: str
    rel: str
    kind: str                       # struct | interface | alias | other
    node: Node
    src: bytes
    fields: dict[str, Node] = field(default_factory=dict)       # field name -> type node
    embedded: list[Node] = field(default_factory=list)
    imethods: dict[str, int] = field(default_factory=dict)      # interface method -> line
    iembeds: list[Node] = field(default_factory=list)
    alias_of: Node | None = None


@dataclass
class _Pkg:
    key: tuple[str, str]
    funcs: dict[str, list] = field(default_factory=dict)        # name -> [(rel, line, node)]
    types: dict[str, _Type] = field(default_factory=dict)
    methods: dict[tuple[str, str], list] = field(default_factory=dict)
    vars: dict[str, tuple] = field(default_factory=dict)        # name -> (file, type_node|None, value_node|None)
    dup_types: set[str] = field(default_factory=set)
    type_defs: dict[str, list] = field(default_factory=dict)    # name -> [_Type], every declaration (build-tag variants)


@dataclass
class _File:
    rel: str
    src: bytes
    root: Node
    pkg: _Pkg
    imports: dict[str, tuple | None] = field(default_factory=dict)   # alias -> package key (None = outside repo)
    default_build: bool = True      # in the default linux/amd64 build with no extra tags (references only)


_GOOS = {"aix", "android", "darwin", "dragonfly", "freebsd", "hurd", "illumos", "ios", "js", "linux", "nacl", "netbsd",
         "openbsd", "plan9", "solaris", "wasip1", "windows", "zos"}
_GOARCH = {"386", "amd64", "amd64p32", "arm", "arm64", "arm64be", "armbe", "loong64", "mips", "mips64", "mips64le",
           "mips64p32", "mips64p32le", "mipsle", "ppc", "ppc64", "ppc64le", "riscv", "riscv64", "s390", "s390x", "sparc",
           "sparc64", "wasm"}
_BUILD_ON = {"linux", "amd64", "unix", "gc", "cgo"}


def _default_build(fname: str, head: str) -> bool:
    """Whether a file is in the default build (linux/amd64, no extra tags), from its name suffix and `//go:build` line.
    Only used to pick one of several build-tag variants of a name for a reference; the call graph does not read it."""
    parts = fname[:-3].split("_")
    if parts and parts[-1] == "test":
        parts = parts[:-1]
    if len(parts) >= 3 and parts[-2] in _GOOS and parts[-1] in _GOARCH:
        if parts[-2] != "linux" or parts[-1] != "amd64":
            return False
    elif len(parts) >= 2 and (parts[-1] in _GOOS or parts[-1] in _GOARCH) and parts[-1] not in ("linux", "amd64"):
        return False
    m = re.search(r"^//go:build\s+(.+)$", head, re.M)
    if not m:
        return True
    expr = m.group(1).strip()
    if not re.fullmatch(r"[\w.!&|() \t]+", expr):
        return True
    value = _eval_build_expr(re.findall(r"[\w.]+|&&|\|\||[!()]", expr))
    return True if value is None else value


def _eval_build_expr(tokens: list[str]) -> bool | None:
    """Evaluate a `//go:build` expression (`a && !(b || c)`) for the default build; None when it does not parse."""
    pos = 0

    def atom() -> bool:
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError
        t = tokens[pos]
        pos += 1
        if t == "!":
            return not atom()
        if t == "(":
            v = disj()
            if pos >= len(tokens) or tokens[pos] != ")":
                raise ValueError
            pos += 1
            return v
        if t in ("&&", "||", ")"):
            raise ValueError
        return t in _BUILD_ON or t.startswith("go1")

    def conj() -> bool:
        nonlocal pos
        v = atom()
        while pos < len(tokens) and tokens[pos] == "&&":
            pos += 1
            v = atom() and v
        return v

    def disj() -> bool:
        nonlocal pos
        v = conj()
        while pos < len(tokens) and tokens[pos] == "||":
            pos += 1
            v = conj() or v
        return v

    try:
        v = disj()
    except (ValueError, RecursionError):
        return None
    return v if pos == len(tokens) else None


def _go_files(repo: Path) -> list[Path]:
    return source_files(repo, {".go"})


def _modules(repo: Path) -> list[tuple[str, str]]:
    mods = []
    for gm in repo.rglob("go.mod"):
        if any(part in _g.IGNORED_DIRS for part in gm.relative_to(repo).parts[:-1]):
            continue
        try:
            text = gm.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        m = re.search(r"^module\s+(\S+)", text, re.M)
        if m:
            mods.append((m.group(1).strip('"'), gm.parent.relative_to(repo).as_posix() if gm.parent != repo else ""))
    return sorted(mods, key=lambda x: -len(x[0]))


def extract_go(repo: Path, graph: CallGraph) -> None:
    mods = _modules(repo)
    pkgs: dict[tuple[str, str], _Pkg] = {}
    files: list[_File] = []
    dir_pkgs: dict[str, dict[str, int]] = {}

    def pkg_for(key):
        return pkgs.setdefault(key, _Pkg(key))

    for path in _go_files(repo):
        try:
            src = path.read_bytes()
        except OSError:
            continue
        head = src[:2000].decode(errors="ignore")
        if re.search(r"^//go:build\s+ignore\b", head, re.M):
            continue
        root = _PARSER.parse(src).root_node
        clause = next((c for c in root.children if c.type == "package_clause"), None)
        if clause is None:
            continue
        pkg_id = next((c for c in clause.children if c.type == "package_identifier"), None)
        if pkg_id is None:
            continue
        name = _t(src, pkg_id)
        rel = path.relative_to(repo).as_posix()
        d = PurePosixPath(rel).parent.as_posix()
        pkg = pkg_for((d, name))
        dir_pkgs.setdefault(d, {})
        if not name.endswith("_test"):
            dir_pkgs[d][name] = dir_pkgs[d].get(name, 0) + 1
        files.append(_File(rel, src, root, pkg, default_build=_default_build(path.name, head)))

    def dir_of_import(path: str) -> str | None:
        for modpath, moddir in mods:
            if path == modpath or path.startswith(modpath + "/"):
                rest = path[len(modpath):].lstrip("/")
                return (PurePosixPath(moddir) / rest).as_posix() if (moddir or rest) else "."
        return None

    def key_for_dir(d: str):
        names = dir_pkgs.get(d)
        if not names:
            return None
        return (d, max(names, key=lambda n: names[n]))

    for f in files:
        _index_decls(f)
    for f in files:
        for node in f.root.children:
            if node.type != "import_declaration":
                continue
            specs = []
            for c in node.children:
                if c.type == "import_spec":
                    specs.append(c)
                elif c.type == "import_spec_list":
                    specs.extend(x for x in c.children if x.type == "import_spec")
            for spec in specs:
                pn = spec.child_by_field_name("path")
                if pn is None:
                    continue
                ipath = _t(f.src, pn).strip('"`')
                d = dir_of_import(ipath)
                key = key_for_dir(d) if d is not None else None
                alias_node = spec.child_by_field_name("name")
                if alias_node is not None:
                    alias = _t(f.src, alias_node)
                    if alias in (".", "_"):
                        continue
                elif key is not None:
                    alias = key[1]
                else:
                    alias = ipath.rsplit("/", 1)[-1]
                f.imports[alias] = key
    # An external test package imports its own package under the package's real name.
    for f in files:
        _index_pkg_level(f)
    ctx = _Ctx(pkgs, graph, files)
    for f in files:
        _walk(f, ctx)


class _Ctx:
    def __init__(self, pkgs, graph, files):
        self.pkgs = pkgs
        self.graph = graph
        self._files = {f.rel: f for f in files}

    def file_by_rel(self, rel: str) -> _File:
        return self._files[rel]


def _index_decls(f: _File) -> None:
    src, pkg = f.src, f.pkg
    for node in f.root.children:
        if node.type == "function_declaration":
            nm = node.child_by_field_name("name")
            pkg.funcs.setdefault(_t(src, nm), []).append((f.rel, nm.start_point[0] + 1, node, f))
        elif node.type == "method_declaration":
            recv = node.child_by_field_name("receiver")
            nm = node.child_by_field_name("name")
            tname = _recv_type_name(src, recv)
            if tname:
                pkg.methods.setdefault((tname, _t(src, nm)), []).append((f.rel, nm.start_point[0] + 1, node, f))
        elif node.type == "type_declaration":
            for spec in node.children:
                if spec.type == "type_spec":
                    _index_type(f, spec)
                elif spec.type == "type_alias":
                    _index_type(f, spec)


def _recv_type_name(src: bytes, recv: Node | None) -> str | None:
    if recv is None:
        return None
    for p in recv.named_children:
        t = p.child_by_field_name("type")
        while t is not None and t.type in ("pointer_type", "parenthesized_type"):
            t = t.named_children[0] if t.named_children else None
        if t is not None and t.type == "generic_type":
            t = t.child_by_field_name("type")
        if t is not None and t.type == "type_identifier":
            return _t(src, t)
    return None


def _index_type(f: _File, spec: Node) -> None:
    src = f.src
    nm = spec.child_by_field_name("name")
    ty = spec.child_by_field_name("type")
    if nm is None or ty is None:
        return
    name = _t(src, nm)
    # `type T = interface{...}` and `type T = struct{...}` name the literal type itself, so they index like a defined type.
    kind = ("struct" if ty.type == "struct_type" else "interface" if ty.type == "interface_type"
            else "alias" if spec.type == "type_alias" else "other")
    td = _Type(name, f.rel, kind, spec, src)
    if kind == "alias":
        td.alias_of = ty
    if ty.type == "struct_type":
        body = next((c for c in ty.children if c.type == "field_declaration_list"), None)
        for fd in (body.children if body else []):
            if fd.type != "field_declaration":
                continue
            names = fd.children_by_field_name("name")
            tn = fd.child_by_field_name("type")
            if tn is None:
                continue
            if names:
                for n in names:
                    td.fields[_t(src, n)] = tn
            else:
                td.embedded.append(tn)
    elif ty.type == "interface_type":
        for c in ty.children:
            if c.type == "method_elem":
                mn = c.child_by_field_name("name")
                td.imethods[_t(src, mn)] = mn.start_point[0] + 1
            elif c.type == "type_elem" and c.named_children and c.named_children[0].type in ("type_identifier", "qualified_type", "generic_type"):
                td.iembeds.append(c.named_children[0])
    if name in f.pkg.types:
        f.pkg.dup_types.add(name)
    f.pkg.types[name] = td
    f.pkg.type_defs.setdefault(name, []).append((td, f.default_build))


def _index_pkg_level(f: _File) -> None:
    src = f.src
    for node in f.root.children:
        if node.type != "var_declaration":
            continue
        specs = []
        for c in node.children:
            if c.type == "var_spec":
                specs.append(c)
            elif c.type == "var_spec_list":
                specs.extend(x for x in c.children if x.type == "var_spec")
        for spec in specs:
            names = spec.children_by_field_name("name")
            ty = spec.child_by_field_name("type")
            val = spec.child_by_field_name("value")
            vals = val.named_children if val is not None else []
            for i, n in enumerate(names):
                v = vals[i] if len(vals) == len(names) else None
                nm = _t(src, n)
                if nm in f.pkg.vars:
                    f.pkg.vars[nm] = (None, None, None)  # redeclared across files: ambiguous
                else:
                    f.pkg.vars[nm] = (f, ty, v)


def _walk(f: _File, ctx: _Ctx) -> None:
    W = _Walker(f, ctx)
    for node in f.root.children:
        if node.type == "function_declaration":
            nm = _t(f.src, node.child_by_field_name("name"))
            W.function(node, nm, None)
        elif node.type == "method_declaration":
            nm = _t(f.src, node.child_by_field_name("name"))
            tname = _recv_type_name(f.src, node.child_by_field_name("receiver"))
            W.function(node, f"{tname}.{nm}" if tname else nm, tname)
        elif node.type == "var_declaration":
            W.visit(node, _Scope(None), "<package>")
        elif node.type == "type_declaration":
            for spec in node.named_children:
                nm = spec.child_by_field_name("name")
                if spec.type in ("type_spec", "type_alias") and nm is not None:
                    env = _Scope(None)
                    W.bind_type_params(spec.child_by_field_name("type_parameters"), env)
                    W.ref_walk(spec.child_by_field_name("type_parameters"), env, _t(f.src, nm))
                    W.ref_walk(spec.child_by_field_name("type"), env, _t(f.src, nm))
        elif node.type == "const_declaration":
            for spec in node.named_children:
                if spec.type == "const_spec":
                    W.ref_walk(spec.child_by_field_name("type"), _Scope(None), "<package>")


class _Walker:
    def __init__(self, f: _File, ctx: _Ctx):
        self.f = f
        self.src = f.src
        self.ctx = ctx
        self.pkgs = ctx.pkgs

    # ---------- declarations lookups ----------
    def resolve_type(self, node: Node | None, f: _File | None = None, depth: int = 0):
        """Type expression -> ("T", pkgkey, name) for a named in-repo type, else None."""
        f = f or self.f
        if node is None or depth > 6:
            return None
        t = node.type
        if t in ("pointer_type", "parenthesized_type", "type_elem"):
            return self.resolve_type(node.named_children[0] if node.named_children else None, f, depth + 1)
        if t == "generic_type":
            return self.resolve_type(node.child_by_field_name("type"), f, depth + 1)
        if t == "type_identifier":
            name = _t(f.src, node)
            td = f.pkg.types.get(name)
            if td is None or name in f.pkg.dup_types:
                return None
            if td.kind == "alias" and td.alias_of is not None:
                return self.resolve_type(td.alias_of, self._file_of(td), depth + 1)
            return ("T", f.pkg.key, name)
        if t == "qualified_type":
            alias = _t(f.src, node.child_by_field_name("package"))
            key = f.imports.get(alias)
            pkg = self.pkgs.get(key) if key else None
            name = _t(f.src, node.child_by_field_name("name"))
            if pkg is None or name not in pkg.types or name in pkg.dup_types:
                return None
            td = pkg.types[name]
            if td.kind == "alias" and td.alias_of is not None:
                return self.resolve_type(td.alias_of, self._file_of(td), depth + 1)
            return ("T", key, name)
        return None

    def elem_ref(self, node: Node | None, f: _File | None = None):
        """Element type of a slice, array or map type node (the value type for a map), when it is a named in-repo type."""
        f = f or self.f
        while node is not None and node.type in ("parenthesized_type", "pointer_type") and node.named_children:
            node = node.named_children[0]
        if node is None:
            return None
        if node.type == "map_type":
            return self.resolve_type(node.child_by_field_name("value"), f)
        if node.type in ("slice_type", "array_type"):
            return self.resolve_type(node.child_by_field_name("element"), f)
        if node.type == "channel_type":
            return self.resolve_type(node.child_by_field_name("value"), f)
        if node.type == "type_identifier":  # `type L []*A`
            name = _t(f.src, node)
            td = None if name in f.pkg.dup_types else f.pkg.types.get(name)
            under = td.node.child_by_field_name("type") if td is not None else None
            if under is not None and under.type in ("slice_type", "array_type", "map_type", "channel_type"):
                return self.elem_ref(under, self._file_of(td))
        return None

    def bind_elem(self, env, name: str, elem) -> None:
        if elem is not None and name != "_":
            env.vars["[]" + name] = elem

    def elem_of(self, expr: Node | None, env, depth: int = 0):
        if expr is None or depth > 4:
            return None
        t = expr.type
        if t == "parenthesized_expression":
            return self.elem_of(expr.named_children[0] if expr.named_children else None, env, depth + 1)
        if t == "identifier":
            found, ty = env.element(_t(self.src, expr))
            if found:
                return ty
            v = self.f.pkg.vars.get(_t(self.src, expr))
            return self.elem_ref(v[1], v[0]) if v and v[1] is not None and v[0] is not None else None
        if t == "composite_literal":
            return self.elem_ref(expr.child_by_field_name("type"))
        if t == "call_expression":
            fn = expr.child_by_field_name("function")
            args = expr.child_by_field_name("arguments")
            if fn is not None and _t(self.src, fn) in ("make", "new") and args is not None and args.named_children:
                return self.elem_ref(args.named_children[0])
            return None
        if t == "selector_expression":
            recv = self.type_of(expr.child_by_field_name("operand"), env, depth + 1)
            if recv is None:
                return None
            m = self.lookup_member(recv, _t(self.src, expr.child_by_field_name("field")))
            if m and m[0] == "field":
                return self.elem_ref(m[1], m[2])
        return None

    def _file_of(self, td: _Type) -> _File:
        return self.ctx.file_by_rel(td.rel)

    def type_decl(self, ref):
        return self.pkgs[ref[1]].types[ref[2]]

    def lookup_member(self, ref, name: str, depth: int = 0):
        """Method or field `name` on named type `ref`, walking embedded types.
        -> ("method", rel, line, qual, def_file) | ("field", type_node, file) | None (absent or ambiguous)."""
        if depth > 4:
            return None
        pkg = self.pkgs[ref[1]]
        td = pkg.types[ref[2]]
        defs = pkg.methods.get((ref[2], name))
        if defs:
            if len(defs) != 1:
                return None
            rel, line, node, df = defs[0]
            return ("method", rel, line, f"{ref[2]}.{name}", df)
        if td.kind == "interface":
            if name in td.imethods:
                return ("method", td.rel, td.imethods[name], f"{ref[2]}.{name}", None)
            hits = []
            for emb in td.iembeds:
                er = self.resolve_type(emb, self.file_for(pkg, td))
                if er is not None:
                    h = self.lookup_member(er, name, depth + 1)
                    if h:
                        hits.append(h)
            return hits[0] if len(hits) == 1 else None
        if name in td.fields:
            return ("field", td.fields[name], self.file_for(pkg, td))
        hits = []
        for emb in td.embedded:
            er = self.resolve_type(emb, self.file_for(pkg, td))
            if er is not None:
                h = self.lookup_member(er, name, depth + 1)
                if h:
                    hits.append(h)
        # embedded field named like the type itself, e.g. s.Base
        for emb in td.embedded:
            er = self.resolve_type(emb, self.file_for(pkg, td))
            if er is not None and er[2] == name:
                hits.append(("field", emb, self.file_for(pkg, td)))
        return hits[0] if len(hits) == 1 else None

    def file_for(self, pkg: _Pkg, td: _Type) -> _File:
        return self.ctx.file_by_rel(td.rel)

    # ---------- function walk (lexical scopes, in source order) ----------
    def function(self, node: Node, qual: str, recv_type: str | None) -> None:
        env = _Scope(None)
        self.bind_type_params(node.child_by_field_name("type_parameters"), env)
        self.bind_receiver_type_params(node.child_by_field_name("receiver"), env)
        for key in ("type_parameters", "receiver", "parameters", "result"):
            self.ref_walk(node.child_by_field_name(key), env, qual)
        for key in ("receiver", "parameters"):
            self.bind_params(node.child_by_field_name(key), env)
        res = node.child_by_field_name("result")
        if res is not None and res.type == "parameter_list":
            self.bind_params(res, env)
        body = node.child_by_field_name("body")
        if body is not None:
            self.visit(body, env, qual)

    def bind_params(self, plist: Node | None, env: "_Scope") -> None:
        for p in (plist.named_children if plist is not None else []):
            if p.type in ("parameter_declaration", "variadic_parameter_declaration"):
                ty = None if p.type == "variadic_parameter_declaration" else self.resolve_type(p.child_by_field_name("type"))
                elem = self.elem_ref(p.child_by_field_name("type")) if p.type == "parameter_declaration" else None
                for n in p.children_by_field_name("name"):
                    env.bind(_t(self.src, n), ty)
                    self.bind_elem(env, _t(self.src, n), elem)

    def visit(self, n: Node, env: "_Scope", qual: str) -> None:
        t = n.type
        src = self.src
        if t in ("type_identifier", "qualified_type"):
            self.ref_type(n, env, qual)
            return
        if t == "identifier":
            self.ref_ident(n, env, qual)
        elif t == "selector_expression":
            self.ref_selector(n, env, qual)
        elif t == "type_declaration":
            for spec in n.named_children:      # a block-local type hides a package type of the same name
                nm = spec.child_by_field_name("name")
                if nm is not None:
                    env.vars[_LT + _t(src, nm)] = True
        if t == "func_literal":
            for key in ("parameters", "result"):
                self.ref_walk(n.child_by_field_name(key), env, qual)
            inner = env.child()
            self.bind_params(n.child_by_field_name("parameters"), inner)
            r = n.child_by_field_name("result")
            if r is not None and r.type == "parameter_list":
                self.bind_params(r, inner)
            body = n.child_by_field_name("body")
            if body is not None:
                self.visit(body, inner, qual)
            return
        if t in ("block", "if_statement", "for_statement", "expression_switch_statement", "type_switch_statement",
                 "select_statement", "expression_case", "default_case", "type_case", "communication_case"):
            env = env.child()
            if t == "type_switch_statement":
                env.vars["#switch"] = None   # its cases bind its own alias only, never an enclosing switch's
                alias = n.child_by_field_name("alias")
                for c in (alias.named_children if alias is not None and alias.type == "expression_list" else [alias] if alias is not None else []):
                    if c.type == "identifier":
                        env.bind(_t(src, c), None)
                        env.vars["#switch"] = _t(src, c)
            if t == "type_case":  # in `case *A:` the switched name is an *A; with two types it keeps the interface
                found, name = env.lookup("#switch")
                types = n.children_by_field_name("type")
                if found and name and len(types) == 1:
                    env.bind(name, self.resolve_type(types[0]))
        if t == "short_var_declaration":
            right = n.child_by_field_name("right")
            left = n.child_by_field_name("left")
            if right is not None:
                self.visit(right, env, qual)
            lnames = list(left.named_children) if left is not None else []
            rvals = list(right.named_children) if right is not None else []
            for i, ln in enumerate(lnames):
                if ln.type != "identifier":
                    continue
                nm = _t(src, ln)
                if nm == "_" or env.has_here(nm):
                    continue  # `:=` re-using a name from the same scope assigns; its static type is unchanged
                ty = None
                if len(lnames) == len(rvals):
                    ty = self.type_of(rvals[i], env)
                elif len(rvals) == 1:
                    ty = self.tuple_type(rvals[0], i, len(lnames), env)
                env.bind(nm, ty)
                if len(lnames) == len(rvals):
                    self.bind_elem(env, nm, self.elem_of(rvals[i], env))
            return
        if t == "var_spec":
            val = n.child_by_field_name("value")
            if val is not None:
                self.visit(val, env, qual)
            names = n.children_by_field_name("name")
            ty_node = n.child_by_field_name("type")
            self.ref_walk(ty_node, env, qual)
            vals = list(val.named_children) if val is not None else []
            for i, nm in enumerate(names):
                ty = None
                if ty_node is not None:
                    ty = self.resolve_type(ty_node)
                elif len(vals) == len(names):
                    ty = self.type_of(vals[i], env)
                elif len(vals) == 1:
                    ty = self.tuple_type(vals[0], i, len(names), env)
                env.bind(_t(src, nm), ty)
                if ty_node is not None:
                    self.bind_elem(env, _t(src, nm), self.elem_ref(ty_node))
                elif len(vals) == len(names):
                    self.bind_elem(env, _t(src, nm), self.elem_of(vals[i], env))
            return
        if t == "range_clause":
            right = n.child_by_field_name("right")
            if right is not None:
                self.visit(right, env, qual)
            left = n.child_by_field_name("left")
            lcs = list(left.named_children) if left is not None else []
            relem = self.elem_of(right, env) if len(lcs) == 2 else None
            for k, c in enumerate(lcs):
                if c.type == "identifier":
                    env.bind(_t(src, c), relem if k == 1 else None)
            return
        if t == "call_expression":
            self.one_call(n, qual, env, self.ctx.graph)
        for c in n.children:
            self.visit(c, env, qual)

    def tuple_type(self, expr: Node, i: int, n: int, env):
        if expr.type == "index_expression" and i == 0 and n == 2:
            return self.type_of(expr, env)
        if expr.type == "type_assertion_expression" and i == 0 and n == 2:
            return self.resolve_type(expr.child_by_field_name("type"))
        if expr.type == "call_expression":
            rs = self.call_results(expr, env, 0)
            if rs and len(rs) == n:
                return rs[i]
        return None

    # ---------- typing ----------
    def type_of(self, expr: Node | None, env: "_Scope", depth: int = 0):
        if expr is None or depth > 5:
            return None
        t = expr.type
        src = self.src
        if t == "parenthesized_expression":
            return self.type_of(expr.named_children[0] if expr.named_children else None, env, depth + 1)
        if t == "unary_expression":
            op = expr.child_by_field_name("operator")
            if op is not None and _t(src, op) == "&":
                return self.type_of(expr.child_by_field_name("operand"), env, depth + 1)
            if op is not None and _t(src, op) == "<-":
                return self.elem_of(expr.child_by_field_name("operand"), env, depth + 1)
            return None
        if t == "composite_literal":
            return self.resolve_type(expr.child_by_field_name("type"))
        if t == "identifier":
            name = _t(src, expr)
            found, ty = env.lookup(name)
            if found:
                return ty
            return self.pkg_var_type(self.f, self.f.pkg, name, depth)
        if t == "type_assertion_expression":
            return self.resolve_type(expr.child_by_field_name("type"))
        if t == "index_expression":
            return self.elem_of(expr.child_by_field_name("operand"), env, depth + 1)
        if t == "selector_expression":
            operand = expr.child_by_field_name("operand")
            fld = _t(src, expr.child_by_field_name("field"))
            if operand.type == "identifier" and not env.lookup(_t(src, operand))[0] and _t(src, operand) in self.f.imports:
                key = self.f.imports[_t(src, operand)]
                pkg = self.pkgs.get(key) if key else None
                if pkg is None:
                    return None
                return self.pkg_var_type(None, pkg, fld, depth)
            recv = self.type_of(operand, env, depth + 1)
            if recv is None:
                return None
            m = self.lookup_member(recv, fld)
            if m and m[0] == "field":
                return self.resolve_type(m[1], m[2])
            return None
        if t == "call_expression":
            rs = self.call_results(expr, env, depth)
            return rs[0] if rs and len(rs) == 1 else None
        return None

    def pkg_var_type(self, f, pkg: _Pkg, name: str, depth: int):
        v = pkg.vars.get(name)
        if not v or v[0] is None:
            return None
        vf, ty, val = v
        if ty is not None:
            return self.resolve_type(ty, vf)
        if val is not None and depth < 4:
            return _Walker(vf, self.ctx).type_of(val, _Scope(None), depth + 1)
        return None

    def result_types(self, node: Node, df: _File):
        res = node.child_by_field_name("result")
        out = []
        if res is None:
            return out
        w = _Walker(df, self.ctx)
        if res.type == "parameter_list":
            for p in res.named_children:
                if p.type != "parameter_declaration":
                    continue
                ty = p.child_by_field_name("type")
                for _ in range(max(1, len(p.children_by_field_name("name")))):
                    out.append(w.resolve_type(ty))
        else:
            out.append(w.resolve_type(res))
        return out

    def callee_target(self, call: Node, env: "_Scope", depth: int = 0):
        """-> ("func"|"method", rel, line, qual, decl_node, decl_file) or None."""
        src = self.src
        fn = call.child_by_field_name("function")
        while fn is not None and fn.type == "parenthesized_expression":
            fn = fn.named_children[0] if fn.named_children else None
        if fn is None:
            return None
        if fn.type in ("generic_type", "index_expression"):
            fn = fn.child_by_field_name("type") or fn.child_by_field_name("operand")
            if fn is None:
                return None
        if fn.type == "identifier":
            name = _t(src, fn)
            if env.lookup(name)[0] or name in _BUILTIN_FUNCS:
                return None
            defs = self.f.pkg.funcs.get(name)
            if defs and len(defs) == 1:
                rel, line, node, df = defs[0]
                return ("func", rel, line, name, node, df)
            return None
        if fn.type == "selector_expression":
            operand = fn.child_by_field_name("operand")
            name = _t(src, fn.child_by_field_name("field"))
            if operand.type == "identifier" and not env.lookup(_t(src, operand))[0] and _t(src, operand) in self.f.imports and self.f.pkg.vars.get(_t(src, operand)) is None:
                key = self.f.imports[_t(src, operand)]
                pkg = self.pkgs.get(key) if key else None
                if pkg is None:
                    return None
                defs = pkg.funcs.get(name)
                if defs and len(defs) == 1:
                    rel, line, node, df = defs[0]
                    return ("func", rel, line, name, node, df)
                return None
            recv = self.type_of(operand, env, depth + 1)
            if recv is None:
                return None
            m = self.lookup_member(recv, name)
            if m and m[0] == "method":
                defs = self.pkgs[recv[1]].methods.get((recv[2], name))
                node = defs[0][2] if defs else None
                return ("method", m[1], m[2], m[3], node, m[4])
        return None

    def call_results(self, call: Node, env: "_Scope", depth: int):
        fn = call.child_by_field_name("function")
        src = self.src
        if fn is not None and fn.type == "identifier":
            name = _t(src, fn)
            if name == "new" and not env.lookup(name)[0]:
                args = call.child_by_field_name("arguments")
                if args is not None and args.named_children:
                    return [self.resolve_type(args.named_children[0])]
            if not env.lookup(name)[0]:
                td = self.f.pkg.types.get(name)
                if td is not None:  # conversion T(x)
                    return [self.resolve_type(fn)]
        tgt = self.callee_target(call, env, depth + 1)
        if tgt and tgt[4] is not None and tgt[5] is not None:
            return self.result_types(tgt[4], tgt[5])
        if fn is not None and fn.type == "selector_expression":  # a call of a field that holds a function
            recv = self.type_of(fn.child_by_field_name("operand"), env, depth + 1)
            m = self.lookup_member(recv, _t(src, fn.child_by_field_name("field"))) if recv is not None else None
            if m and m[0] == "field" and m[1].type == "function_type":
                return self.result_types(m[1], m[2])
        return None

    def is_external(self, fn: Node, env: "_Scope") -> bool:
        while fn is not None and fn.type == "parenthesized_expression":
            fn = fn.named_children[0] if fn.named_children else None
        if fn is None:
            return False
        if fn.type == "identifier":
            n = _t(self.src, fn)
            return n in _BUILTIN_FUNCS and not env.lookup(n)[0]
        if fn.type == "selector_expression":
            op = fn.child_by_field_name("operand")
            if op is not None and op.type == "identifier":
                n = _t(self.src, op)
                return not env.lookup(n)[0] and n in self.f.imports and self.f.imports[n] is None
        return False

    # ---------- references (kept off the call graph: they only read the scope and write graph.refs) ----------
    def bind_type_params(self, tpl: Node | None, env: "_Scope") -> None:
        for d in (tpl.named_children if tpl is not None else []):
            if d.type == "type_parameter_declaration":
                for nm in d.children_by_field_name("name"):
                    env.vars[_LT + _t(self.src, nm)] = True

    def bind_receiver_type_params(self, recv: Node | None, env: "_Scope") -> None:
        """`func (s *S[K, V]) M()` declares K and V in the receiver's type arguments."""
        for p in (recv.named_children if recv is not None else []):
            t = p.child_by_field_name("type")
            while t is not None and t.type in ("pointer_type", "parenthesized_type") and t.named_children:
                t = t.named_children[0]
            args = t.child_by_field_name("type_arguments") if t is not None and t.type == "generic_type" else None
            for el in (args.named_children if args is not None else []):
                for c in ([el] if el.type == "type_identifier" else el.named_children):
                    if c.type == "type_identifier":
                        env.vars[_LT + _t(self.src, c)] = True

    def ref_walk(self, n: Node | None, env: "_Scope", holder: str) -> None:
        """References in a part of the tree the call walk does not visit: signatures and type declarations."""
        if n is None:
            return
        if n.type in ("type_identifier", "qualified_type"):
            self.ref_type(n, env, holder)
            return
        for c in n.children:
            self.ref_walk(c, env, holder)

    def ref_emit(self, holder: str, node: Node, rel: str, qual: str, line: int, kind: str) -> None:
        self.ctx.graph.ref(RefEdge(self.f.rel, holder, node.start_point[0] + 1, rel, qual, kind, "resolved", line,
                                   node.start_point[1]))

    @staticmethod
    def ref_type_def(pkg: _Pkg, name: str):
        """The declaration a reference to type `name` means: the only one, or the only one in the default build when
        build-tag variants declare it more than once."""
        if name not in pkg.dup_types:
            return pkg.types.get(name)
        ok = [td for td, default in pkg.type_defs.get(name, ()) if default]
        return ok[0] if len(ok) == 1 else None

    @staticmethod
    def ref_func_def(defs):
        """(rel, line) of the function a value reference means, by the same rule."""
        if len(defs) == 1:
            return defs[0][0], defs[0][1]
        ok = [d for d in defs if d[3].default_build]
        return (ok[0][0], ok[0][1]) if len(ok) == 1 else None

    @staticmethod
    def type_line(td: _Type) -> int:
        nm = td.node.child_by_field_name("name")
        return (nm if nm is not None else td.node).start_point[0] + 1

    @staticmethod
    def embed_kind(n: Node) -> str:
        """"inherits" for a type embedded in a struct (`struct{ Base; *pkg.Other }`) or in an interface."""
        cur = n
        while cur.parent is not None and cur.parent.type in ("pointer_type", "generic_type") and \
                cur.parent.named_children and cur.parent.named_children[0] == cur:
            cur = cur.parent
        p = cur.parent
        if p is not None and p.type == "field_declaration" and not p.children_by_field_name("name"):
            return "inherits"
        if p is not None and p.type == "type_elem" and len(p.named_children) == 1 and \
                p.parent is not None and p.parent.type == "interface_type":
            return "inherits"
        return "type_ref"

    def ref_type(self, n: Node, env: "_Scope", holder: str) -> None:
        graph = self.ctx.graph
        p = n.parent
        if n.type == "type_identifier":
            if p is not None and p.type in ("type_spec", "type_alias") and p.child_by_field_name("name") == n:
                return          # the definition itself
            name = _t(self.src, n)
            if env.lookup(_LT + name)[0]:
                return          # a type parameter or a block-local type: not a package definition
            pkg = self.f.pkg
            td = self.ref_type_def(pkg, name)
            if td is not None:
                self.ref_emit(holder, n, td.rel, name, self.type_line(td), self.embed_kind(n))
            elif name in _BUILTIN_TYPES and name not in pkg.types:
                graph.ref_miss(True)
            elif name in pkg.funcs:
                return          # an explicit generic call `F[int](x)` the grammar reads as a conversion: not a reference
            else:
                graph.ref_miss(False)
            return
        # qualified_type: pkg.Name
        alias_node, name_node = n.child_by_field_name("package"), n.child_by_field_name("name")
        if alias_node is None or name_node is None:
            return
        alias = _t(self.src, alias_node)
        if alias not in self.f.imports:
            graph.ref_miss(False)
            return
        key = self.f.imports[alias]
        pkg = self.pkgs.get(key) if key else None
        if pkg is None:
            graph.ref_miss(True)
            return
        name = _t(self.src, name_node)
        td = self.ref_type_def(pkg, name)
        if td is not None:
            self.ref_emit(holder, name_node, td.rel, name, self.type_line(td), self.embed_kind(n))
        else:
            graph.ref_miss(False)

    @staticmethod
    def is_callee(n: Node) -> bool:
        cur = n
        while cur.parent is not None:
            p = cur.parent
            if p.type == "parenthesized_expression" or (p.type in ("index_expression", "generic_type") and
                                                        p.named_children and p.named_children[0] == cur):
                cur = p
                continue
            return p.type == "call_expression" and p.child_by_field_name("function") == cur
        return False

    def ref_ident(self, n: Node, env: "_Scope", holder: str) -> None:
        """A free name in an expression: a package function used as a value, or a type named in value position
        (a conversion `T(x)`, the receiver of a method expression `T.M`, a type argument)."""
        p = n.parent
        if p is None:
            return
        if p.type in _NAME_PARENTS and n in p.children_by_field_name("name"):
            return
        if p.type == "literal_element" and p.parent is not None and p.parent.type == "keyed_element" and \
                p.parent.named_children and p.parent.named_children[0] == p:
            return              # a struct literal's field name
        name = _t(self.src, n)
        if env.lookup(name)[0] or env.lookup(_LT + name)[0]:
            return
        pkg = self.f.pkg
        defs = pkg.funcs.get(name)
        if defs:
            if self.is_callee(n):
                return          # a call: the call graph has it
            d = self.ref_func_def(defs)
            if d is not None:
                self.ref_emit(holder, n, d[0], name, d[1], "value_ref")
            else:
                self.ctx.graph.ref_miss(False)
            return
        if name in pkg.types and name not in self.f.imports:
            td = self.ref_type_def(pkg, name)
            if td is None:
                self.ctx.graph.ref_miss(False)
            else:
                self.ref_emit(holder, n, td.rel, name, self.type_line(td), "type_ref")

    def ref_selector(self, n: Node, env: "_Scope", holder: str) -> None:
        """`pkg.F` or `pkg.T` from an imported package, a method expression `T.M` / `(*T).M`, or a method value `x.M`."""
        operand, fld = n.child_by_field_name("operand"), n.child_by_field_name("field")
        if operand is None or fld is None:
            return
        src, graph = self.src, self.ctx.graph
        name = _t(src, fld)
        callee = self.is_callee(n)
        if operand.type == "identifier" and not env.lookup(_t(src, operand))[0] and _t(src, operand) in self.f.imports \
                and self.f.pkg.vars.get(_t(src, operand)) is None:
            key = self.f.imports[_t(src, operand)]
            pkg = self.pkgs.get(key) if key else None
            if pkg is None:
                if not callee:
                    graph.ref_miss(True)
                return
            defs = pkg.funcs.get(name)
            if defs:
                if callee:
                    return
                d = self.ref_func_def(defs)
                if d is not None:
                    self.ref_emit(holder, fld, d[0], name, d[1], "value_ref")
                else:
                    graph.ref_miss(False)
                return
            if name in pkg.types:
                td = self.ref_type_def(pkg, name)
                if td is None:
                    graph.ref_miss(False)
                else:
                    self.ref_emit(holder, fld, td.rel, name, self.type_line(td), "type_ref")
            return
        if callee:
            return              # a method call: the call graph has it (or left it unresolved)
        recv = self.type_operand(operand, env)
        if recv is None:
            recv = self.type_of(operand, env)
        if recv is None:
            return
        m = self.lookup_member(recv, name)
        if m and m[0] == "method":
            self.ref_emit(holder, fld, m[1], m[3], m[2], "value_ref")

    def type_operand(self, operand: Node, env: "_Scope"):
        """The type named by a method expression's operand: `T`, `pkg.T`, `(*T)`, `(*pkg.T)`."""
        while operand is not None and (operand.type == "parenthesized_expression" or
                                       (operand.type == "unary_expression" and operand.child_by_field_name("operator") is not None
                                        and _t(self.src, operand.child_by_field_name("operator")) == "*")):
            operand = operand.named_children[0] if operand.type == "parenthesized_expression" and operand.named_children \
                else operand.child_by_field_name("operand") if operand.type == "unary_expression" else None
        if operand is None:
            return None
        src = self.src
        if operand.type == "identifier":
            name = _t(src, operand)
            if env.lookup(name)[0] or env.lookup(_LT + name)[0] or name in self.f.pkg.vars:
                return None
            if name in self.f.pkg.types:
                return self.resolve_type_name(self.f, name)
            return None
        if operand.type == "selector_expression":
            op = operand.child_by_field_name("operand")
            if op is not None and op.type == "identifier" and not env.lookup(_t(src, op))[0] and _t(src, op) in self.f.imports:
                key = self.f.imports[_t(src, op)]
                pkg = self.pkgs.get(key) if key else None
                nm = _t(src, operand.child_by_field_name("field"))
                if pkg is not None and nm in pkg.types and nm not in pkg.dup_types:
                    return ("T", key, nm)
        return None

    def resolve_type_name(self, f: _File, name: str):
        if name in f.pkg.dup_types:
            return None
        td = f.pkg.types[name]
        if td.kind == "alias" and td.alias_of is not None:
            return self.resolve_type(td.alias_of, self._file_of(td))
        return ("T", f.pkg.key, name)

    # ---------- emit ----------
    def one_call(self, call: Node, qual: str, env: "_Scope", graph: CallGraph) -> None:
        fn = call.child_by_field_name("function")
        if fn is None:
            return
        if fn.type in ("array_type", "slice_type", "map_type", "channel_type", "interface_type", "struct_type", "pointer_type", "func_type"):
            return
        graph.call_sites += 1
        tgt = self.callee_target(call, env)
        if tgt is None:
            graph.miss(self.is_external(fn, env))
            return
        ident = fn
        while ident is not None and ident.type == "parenthesized_expression":
            ident = ident.named_children[0] if ident.named_children else None
        if ident is not None and ident.type in ("generic_type", "index_expression"):
            ident = ident.child_by_field_name("type") or ident.child_by_field_name("operand")
        name_node = ident.child_by_field_name("field") if ident is not None and ident.type == "selector_expression" else ident
        graph.add(CallEdge(self.f.rel, qual, (name_node if name_node is not None else call).start_point[0] + 1, tgt[1], tgt[3], "resolved", tgt[2], name_node.start_point[1] if name_node is not None else 0))


class _Scope:
    __slots__ = ("vars", "parent")

    def __init__(self, parent):
        self.vars: dict = {}
        self.parent = parent

    def child(self) -> "_Scope":
        return _Scope(self)

    def bind(self, name: str, ty) -> None:
        if name != "_":
            self.vars[name] = ty
            self.vars.pop("[]" + name, None)

    def element(self, name: str):
        """(bound here or above, element type) of the variable `name`: an inner variable hides an outer one's
        element type, known or not."""
        s = self
        while s is not None:
            if name in s.vars or "[]" + name in s.vars:
                return True, s.vars.get("[]" + name)
            s = s.parent
        return False, None

    def has_here(self, name: str) -> bool:
        return name in self.vars

    def lookup(self, name: str):
        s = self
        while s is not None:
            if name in s.vars:
                return True, s.vars[name]
            s = s.parent
        return False, None
