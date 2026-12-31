from __future__ import annotations

import contextvars
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CallEdge:
    caller_file: str
    caller: str          # qualified name inside the file, e.g. "Class.method" or "func"
    line: int            # 1-based line of the call expression
    callee_file: str
    callee: str          # qualified name inside callee_file
    confidence: str      # "resolved" | "inferred"
    callee_line: int = 0 # 1-based line where the callee is defined
    col: int = 0         # 0-based column of the callee name at the call site


# Reference kinds, next to `calls`. A reference names a definition without calling it here:
#   inherits   a class lists the target as a base (superclass, interface, trait, protocol, mixin)
#   type_ref   the target is used as a type: an annotation or declared type, a generic argument, a cast, an instance check,
#              a caught exception type
#   value_ref  the target is used as a value: a function or class handed on (`Depends(get_db)`, a callback, a decorator,
#              a method reference), assigned, returned or compared
REF_KINDS = ("inherits", "type_ref", "value_ref")


@dataclass(frozen=True)
class RefEdge:
    src_file: str
    src: str             # qualified name of the definition holding the reference, or "<module>"
    line: int            # 1-based line of the referring name
    dst_file: str
    dst: str             # qualified name inside dst_file
    kind: str            # one of REF_KINDS
    confidence: str      # "resolved" | "inferred", with the same meaning as for calls
    dst_line: int = 0    # 1-based line where the target is defined
    col: int = 0         # 0-based column of the referring name


@dataclass
class CallGraph:
    edges: set[CallEdge] = field(default_factory=set)
    call_sites: int = 0      # call expressions seen inside a caller; == edges + external + unresolved (an edge may be shared by sites)
    unresolved: int = 0      # no edge and not provably external: ambiguous, untyped, dynamic
    failed_languages: list[str] = field(default_factory=list)  # languages whose extraction raised: their edges are missing
    external: int = 0        # no edge because the target is provably outside the repo (non-repo import, builtin, external type)
    # Per extractor language (`typescript` covers JavaScript): call_sites, edges, external, unresolved. A language whose
    # extraction raised has no row, and is in failed_languages instead.
    by_language: dict[str, dict[str, int]] = field(default_factory=dict)
    # References (REF_KINDS). Kept apart from `edges` so the stored call-graph section, and everything that reads calls,
    # is unchanged. `ref_sites` counts the reference positions an extractor looked at: refs + ref_external + ref_unresolved.
    refs: set[RefEdge] = field(default_factory=set)
    ref_sites: int = 0
    ref_external: int = 0
    ref_unresolved: int = 0
    refs_by_language: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, edge: CallEdge) -> None:
        self.edges.add(edge)

    def ref(self, edge: RefEdge) -> None:
        self.ref_sites += 1
        self.refs.add(edge)

    def ref_miss(self, external: bool = False) -> None:
        """A reference position that produced no edge: outside the repo (a builtin, a library type) or not pinned to one
        definition (a local, an ambiguous or dynamic name)."""
        self.ref_sites += 1
        if external:
            self.ref_external += 1
        else:
            self.ref_unresolved += 1

    def miss(self, external: bool = False) -> None:
        """Record a call site that produced no edge. `external` only when the target is provably outside the repo
        (a non-repo import, a builtin, or a receiver whose declared type is not in the repo)."""
        if external:
            self.external += 1
        else:
            self.unresolved += 1


class RefsOnlyGraph:
    """A stand-in for CallGraph while an extractor walks code its call graph has never walked (an initializer, an
    attribute argument): references go to the real graph, calls and call counters go nowhere, so the call graph and
    its counts stay exactly as they were."""

    def __init__(self, graph: CallGraph) -> None:
        self._graph = graph
        self.call_sites = 0
        self.unresolved = 0
        self.external = 0

    def add(self, edge: CallEdge) -> None:
        pass

    def miss(self, external: bool = False) -> None:
        pass

    def ref(self, edge: RefEdge) -> None:
        self._graph.ref(edge)

    def ref_miss(self, external: bool = False) -> None:
        self._graph.ref_miss(external)


# Paths the scan was told to ignore (.aletheore.json `ignored_paths`); set for the duration of one build_call_graph call.
# A ContextVar, not a module global, so overlapping builds in different threads cannot reset each other's value.
IGNORED_PATHS: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("call_edges_ignored_paths", default=None)


def source_files(repo, suffixes) -> list:
    from ..scanner import graph as _g

    return sorted(p for p in _g._iter_source_files(repo, IGNORED_PATHS.get()) if p.suffix in suffixes)


# ---- decoration macros (C and C++) ------------------------------------------------------------------------------
# `CLI11_INLINE void App::foo() {...}` and `ZEXTERN int ZEXPORT deflate(...)` put a macro where the grammar expects a
# type or a specifier, and tree-sitter then reads the definition as something else. A macro the repository itself
# defines as nothing but decoration (empty, `inline`, `static`, `extern`, a calling convention, `__attribute__((..))`,
# `__declspec(..)`, `[[nodiscard]]`) means nothing to the call graph, so each use is blanked with spaces: every byte
# offset and row stays where it was.
import re as _re

_DEFINE = _re.compile(rb"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)(?!\w|\()[ \t]*(.*?)[ \t]*$", _re.M)
_DEFINE_FN = _re.compile(rb"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)\(([^)]*)\)[ \t]*(.*?)[ \t]*$", _re.M)
_DECOR_WORDS = {
    b"inline", b"static", b"extern", b"constexpr", b"consteval", b"noexcept", b"const", b"__inline", b"__inline__",
    b"__forceinline", b"_inline", b"__cdecl", b"__stdcall", b"__fastcall", b"__vectorcall", b"__thiscall", b"_cdecl",
    b"_stdcall", b"__restrict", b"__restrict__", b"restrict", b"_Noreturn", b"__extension__", b"volatile", b"register",
}
_DECOR_CALLS = _re.compile(rb"extern\s*\"C(?:\+\+)?\"|__attribute__\s*\(\(.*?\)\)|__declspec\s*\([^)]*\)|\[\[[^\]]*\]\]|__attribute\s*\(\(.*?\)\)|_Pragma\s*\([^)]*\)")


def decoration_macros(sources, through_calls: bool = False) -> set[bytes]:
    """Names the given sources define only as decoration, across all of them (a name with any other definition is out).
    With through_calls, a body that only calls another decoration macro is decoration too
    (`#define LOCKABLE THREAD_ANNOTATION_ATTRIBUTE__(lockable)`)."""
    bodies: dict[bytes, list[bytes]] = {}
    fbodies: dict[bytes, list[bytes]] = {}
    for src in sources:
        if b"#" not in src:
            continue
        src = _re.sub(rb"\\[ \t]*\r?\n", b" ", src)       # a body continued on the next line is one body
        for m in _DEFINE.finditer(src):
            body = m.group(2).split(b"//")[0].split(b"/*")[0].strip().rstrip(b"\\").strip()
            bodies.setdefault(m.group(1), []).append(body)
        if through_calls:
            for m in _DEFINE_FN.finditer(src):
                body = m.group(3).split(b"//")[0].split(b"/*")[0].strip().rstrip(b"\\").strip()
                fbodies.setdefault(m.group(1), []).append(body)
    decor: set[bytes] = set()
    fdecor: set[bytes] = set()      # function-like macros that expand to decoration only (`X(a) __attribute__((a))`)
    changed = True
    while changed:
        changed = False
        for name, defs in fbodies.items():
            if name in fdecor or name in bodies:
                continue
            strip = _decor_call_re(fdecor | {b"__attribute__", b"__declspec"})
            if all(not _re.sub(rb"[\s()]+", b"", strip.sub(b" ", d)) for d in defs):
                fdecor.add(name)
                changed = True
        for name, defs in bodies.items():
            if name in decor:
                continue
            ok = True
            pure = 0
            for body in defs:
                rest = _DECOR_CALLS.sub(b" ", body)
                if through_calls and (decor or fdecor):
                    rest = _decor_call_re(decor | fdecor).sub(b" ", rest)
                words = _re.findall(rb"[A-Za-z_]\w*", rest)
                leftover = _re.sub(rb"[A-Za-z_]\w*|[\s()]+", b"", rest)
                if not leftover and all(w in _DECOR_WORDS or w in decor for w in words):
                    pure += 1
                elif not _re.fullmatch(rb"[A-Za-z_]\w*", body):
                    # a platform branch may define it as one other word (`WINAPI`); anything bigger is a real value
                    ok = False
                    break
            if ok and pure:
                decor.add(name)
                changed = True
    return decor


def _decor_call_re(names: set[bytes]):
    """`NAME(...)` for a decoration macro, with one level of nested parentheses."""
    return _re.compile(rb"(?<![\w])(?:" + b"|".join(_re.escape(n) for n in sorted(names, key=len, reverse=True)) +
                       rb")\s*\((?:[^()]|\([^()]*\))*\)")


def blank_decoration_macros(src: bytes, names: set[bytes]) -> bytes:
    """Replace each use of a decoration macro with spaces (never inside a preprocessor line)."""
    if not names:
        return src
    pattern = _re.compile(rb"(?<![\w])(?:" + b"|".join(_re.escape(n) for n in sorted(names, key=len, reverse=True)) + rb")(?![\w(])")
    out = []
    changed = False
    for line in src.split(b"\n"):
        if line.lstrip().startswith(b"#"):
            out.append(line)
            continue
        new = pattern.sub(lambda m: b" " * len(m.group(0)), line)
        changed = changed or new != line
        out.append(new)
    return b"\n".join(out) if changed else src


# ---- conditional compilation inside a declaration or an expression (C and C++) ----------------------------------
# `s->status =\n#ifdef GZIP\n  s->wrap == 2 ? GZIP_STATE :\n#endif\n  INIT_STATE;` is valid C, but the grammar cannot read a
# directive in the middle of an expression, and the function around it is lost. For a file that has parse errors the
# directive lines are blanked (rows are kept) in two ways, all branches kept or only the first branch of each
# `#if`, and the reading with the fewest errors wins.
_COND_DIRECTIVE = _re.compile(rb"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b")


def _error_count(root) -> int:
    count = 0
    stack = [root]
    while stack:
        n = stack.pop()
        if n.type == "ERROR" or n.is_missing:
            count += 1
        if n.has_error:
            stack.extend(n.children)
    return count


def _blank_conditionals(src: bytes, first_branch_only: bool) -> bytes:
    out = []
    stack: list[bool] = []          # True while inside a branch that is dropped (`#else` / `#elif` part)
    drop = False
    for line in src.split(b"\n"):
        m = _COND_DIRECTIVE.match(line)
        if m:
            word = m.group(1)
            if word in (b"if", b"ifdef", b"ifndef"):
                stack.append(drop)
            elif word in (b"else", b"elif"):
                if first_branch_only and stack:
                    drop = True
            elif word == b"endif":
                drop = stack.pop() if stack else False
            out.append(b" " * len(line))
        elif drop and first_branch_only:
            out.append(b" " * len(line))
        else:
            out.append(line)
    return b"\n".join(out)


_BARE_MACRO_LINE = _re.compile(rb"^[ \t]*[A-Z][A-Z0-9_]{2,}(?:\([^;{}]*\))?[ \t]*(?://.*|/\*.*\*/)?$")


def _blank_bare_macro_lines(src: bytes) -> bytes:
    """`CXXOPTS_DIAGNOSTIC_PUSH` / `MY_WARNING("x")` alone on a line, with no semicolon: a statement-like macro the grammar
    cannot place. Blanked (same length) when the line is not inside a multi-line macro definition."""
    out, cont = [], False
    for line in src.split(b"\n"):
        if not cont and _BARE_MACRO_LINE.match(line) and not line.lstrip().startswith(b"#"):
            out.append(b" " * len(line))
        else:
            out.append(line)
        cont = line.rstrip().endswith(b"\\")
    return b"\n".join(out)


def parse_with_conditional_repair(parser, src: bytes, type_macros=None):
    """(source, root): the file as it is, or a repaired reading when that parses with fewer errors. Repairs: macro
    arguments that are types become identifiers; conditional directives are blanked (all branches or the first)."""
    root = parser.parse(src).root_node
    if not root.has_error:
        return src, root
    best_src, best_root, best = src, root, _error_count(root)
    bases = [src]
    if type_macros:
        typed = replace_type_arguments(src, type_macros)
        if typed != src:
            troot = parser.parse(typed).root_node
            errs = _error_count(troot) if troot.has_error else 0
            if errs < best:
                best_src, best_root, best = typed, troot, errs
            bases.append(typed)
    if best == 0:
        return best_src, best_root
    for base in bases[::-1]:
        for first_only in (False, True):
            variant = _blank_conditionals(base, first_only)
            vroot = parser.parse(variant).root_node
            errs = _error_count(vroot) if vroot.has_error else 0
            if errs < best:
                best_src, best_root, best = variant, vroot, errs
            if best == 0:
                return best_src, best_root
    # statement-like macros on their own line, tried on the best reading so far and on the original
    for base in (best_src, src):
        for first_only in (None, False, True):
            variant = _blank_bare_macro_lines(base if first_only is None else _blank_conditionals(base, first_only))
            vroot = parser.parse(variant).root_node
            errs = _error_count(vroot) if vroot.has_error else 0
            if errs < best:
                best_src, best_root, best = variant, vroot, errs
            if best == 0:
                return best_src, best_root
    return best_src, best_root


# ---- function-like macros that take a type (C and C++) ----------------------------------------------------------
# `cast(lua_State *, ls)` and `luaM_newvector(L, n, TString)` pass a type where the grammar wants an expression, and the
# statement around the call is lost. A macro's parameter is a type when its body uses it as a cast or inside `sizeof`;
# for a file that has parse errors each such argument is replaced by a plain identifier (rows are kept).
_FUNC_MACRO = _re.compile(rb"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)\(([^)]*)\)[ \t]*(.*)$", _re.M)


def type_parameter_macros(sources) -> dict[bytes, set[int]]:
    """{macro name: positions of the parameters that are types}."""
    out: dict[bytes, set[int]] = {}
    for src in sources:
        if b"#" not in src:
            continue
        src = _re.sub(rb"\\[ \t]*\r?\n", b" ", src)
        for m in _FUNC_MACRO.finditer(src):
            params = [x.strip() for x in m.group(2).split(b",")]
            body = m.group(3)
            for i, p in enumerate(params):
                if not p or not _re.fullmatch(rb"[A-Za-z_]\w*", p):
                    continue
                q = _re.escape(p)
                if _re.search(rb"\(\s*" + q + rb"\s*\**\s*\)|sizeof\s*\(\s*" + q + rb"\b|\(\s*" + q + rb"\s*\*+\s*\)|\b" + q + rb"\s*\*\s*\)", body):
                    out.setdefault(m.group(1), set()).add(i)
    return out


def _split_call(src: bytes, open_at: int):
    """(args as (start, end) spans, index after the closing paren) for the call whose `(` is at `open_at`, or None."""
    depth = 0
    spans = []
    start = open_at + 1
    i = open_at
    n = len(src)
    while i < n:
        c = src[i:i + 1]
        if c in (b"(", b"[", b"{"):
            depth += 1
        elif c in (b")", b"]", b"}"):
            depth -= 1
            if depth == 0:
                spans.append((start, i))
                return spans, i + 1
        elif c == b"," and depth == 1:
            spans.append((start, i))
            start = i + 1
        elif c in (b'"', b"'"):
            j = i + 1
            while j < n and src[j:j + 1] != c:
                j += 2 if src[j:j + 1] == b"\\" else 1
            i = j
        elif c == b"\n" and depth == 0:
            return None
        i += 1
    return None


def replace_type_arguments(src: bytes, macros: dict[bytes, set[int]]) -> bytes:
    if not macros:
        return src
    pattern = _re.compile(rb"(?<![\w.>])(" + b"|".join(_re.escape(n) for n in sorted(macros, key=len, reverse=True)) + rb")\s*\(")
    out = []
    pos = 0
    for m in pattern.finditer(src):
        if m.start() < pos:
            continue
        if src[:m.start()].rsplit(b"\n", 1)[-1].lstrip().startswith(b"#"):
            continue
        call = _split_call(src, m.end() - 1)
        if call is None:
            continue
        spans, end = call
        edits = [(a, b) for i, (a, b) in enumerate(spans) if i in macros[m.group(1)]]
        if not edits:
            continue
        for a, b in edits:
            body = src[a:b]
            if b'"' in body:
                continue          # a type never contains a string literal: this argument is a value (FMT_THROW(format_error("no date")))
            out.append(src[pos:a])
            out.append(b" _T_" + b"\n" * body.count(b"\n"))
            pos = b
    out.append(src[pos:])
    return b"".join(out)
