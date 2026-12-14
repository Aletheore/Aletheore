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

    def add(self, edge: CallEdge) -> None:
        self.edges.add(edge)

    def miss(self, external: bool = False) -> None:
        """Record a call site that produced no edge. `external` only when the target is provably outside the repo
        (a non-repo import, a builtin, or a receiver whose declared type is not in the repo)."""
        if external:
            self.external += 1
        else:
            self.unresolved += 1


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
_DECOR_WORDS = {
    b"inline", b"static", b"extern", b"constexpr", b"consteval", b"noexcept", b"const", b"__inline", b"__inline__",
    b"__forceinline", b"_inline", b"__cdecl", b"__stdcall", b"__fastcall", b"__vectorcall", b"__thiscall", b"_cdecl",
    b"_stdcall", b"__restrict", b"__restrict__", b"restrict", b"_Noreturn", b"__extension__", b"volatile", b"register",
}
_DECOR_CALLS = _re.compile(rb"__attribute__\s*\(\(.*?\)\)|__declspec\s*\([^)]*\)|\[\[[^\]]*\]\]|__attribute\s*\(\(.*?\)\)|_Pragma\s*\([^)]*\)")


def decoration_macros(sources) -> set[bytes]:
    """Names the given sources define only as decoration, across all of them (a name with any other definition is out)."""
    bodies: dict[bytes, list[bytes]] = {}
    for src in sources:
        if b"#" not in src:
            continue
        for m in _DEFINE.finditer(src):
            body = m.group(2).split(b"//")[0].split(b"/*")[0].strip().rstrip(b"\\").strip()
            bodies.setdefault(m.group(1), []).append(body)
    decor: set[bytes] = set()
    changed = True
    while changed:
        changed = False
        for name, defs in bodies.items():
            if name in decor:
                continue
            ok = True
            pure = 0
            for body in defs:
                rest = _DECOR_CALLS.sub(b" ", body)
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


def parse_with_conditional_repair(parser, src: bytes):
    """(source, root): the file as it is, or a directive-blanked reading when that parses with fewer errors."""
    root = parser.parse(src).root_node
    if not root.has_error or b"#" not in src:
        return src, root
    best_src, best_root, best = src, root, _error_count(root)
    for first_only in (False, True):
        variant = _blank_conditionals(src, first_only)
        vroot = parser.parse(variant).root_node
        errs = _error_count(vroot) if vroot.has_error else 0
        if errs < best:
            best_src, best_root, best = variant, vroot, errs
        if best == 0:
            break
    return best_src, best_root
