"""Reference truth for C and C++ from clang itself, written as a SCIP index so score_references.py reads it unchanged.

No SCIP indexer for C/C++ (scip-clang) could be installed here, so the truth is libclang's own indexer: `c-index-test
-index-file` compiles each translation unit and prints every declaration and every entity reference with its location
and USR. Every reference clang resolves to an in-repo function, method, constructor, class, struct, union, enum, typedef,
alias or enumerator becomes a SCIP reference occurrence; the definition becomes a definition occurrence. A symbol is
`clang c <project> 0 <usr>/<name><suffix>`: suffix `().` for a function-like entity, `#` for a type and for an enumerator
(as Rust's enum variants are scored), so score_references.py's descriptor_kind counts them as fn and cls.

    python clang_to_scip.py --repo R --project NAME --pb2-dir DIR --out R.scip --tu 'src/*.c' --exclude src/x.c \
        -- -Iinclude -DHAVE_CONFIG_H ...

Everything after `--` is passed to clang for every translation unit.
"""
import argparse
import glob
import os
import re
import subprocess  # nosec B404 - benchmark script
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--project", required=True)
ap.add_argument("--pb2-dir", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--tu", action="append", required=True, help="glob of translation units, relative to the repo")
ap.add_argument("--exclude", action="append", default=[])
ap.add_argument("--tool", default="c-index-test-18")
ap.add_argument("--clang", default="clang-18")
ap.add_argument("--active-out", help="also write, per file, the lines this build compiles (JSON); score_references.py "
                                     "--active-lines leaves predictions on other lines unscored, since one build "
                                     "configuration cannot judge the #if branches it never compiles")
ap.add_argument("clang_args", nargs="*")
args = ap.parse_args()
sys.path.insert(0, args.pb2_dir)
import scip_pb2  # noqa: E402

repo = Path(args.repo).resolve()
# entity kinds as c-index-test spells them (older releases with spaces, newer with hyphens)
FN = {"function", "C++ instance method", "C++ static method", "C++ constructor", "C++ destructor", "C++ conversion function",
      "function template", "c++-instance-method", "c++-static-method", "constructor", "destructor", "conversion-function",
      "function-template", "function-template-spec", "conversion-func", "c++-instance-method-template", "c++-static-method-template", "constructor-template"}
TYPE = {"struct", "union", "enum", "typedef", "C++ class", "class template", "class template partial specialization",
        "C++ type alias", "type alias template", "enumerator", "c++-class", "c++-class-template", "type-alias",
        "type-alias-template", "struct-template", "struct-template-spec", "struct-template-partial-spec",
        "c++-class-template-spec", "c++-class-template-partial-spec", "union-template", "enum-constant"}
LINE = re.compile(r"^\[(indexDeclaration|indexEntityReference)\]: kind: ([^|]+?) \| name: ([^|]*?) \| USR: (\S+) \|.*?\| loc: (?:(\S+?):)?(\d+):(\d+) \|")


def rel_of(tu_dir: Path, path: str):
    p = (tu_dir / path).resolve() if not os.path.isabs(path) else Path(path).resolve()
    try:
        return p.relative_to(repo).as_posix()
    except ValueError:
        return None                      # a system header


def index(tu: str):
    tu_path = repo / tu
    cmd = [args.tool, "-index-file", tu_path.name] + list(args.clang_args)
    out = subprocess.run(cmd, cwd=tu_path.parent, capture_output=True, text=True, errors="replace").stdout  # nosec B603 - benchmark script, fixed tool
    rows = []
    for line in out.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        what, kind, name, usr, path, ln, col = m.groups()
        if kind not in FN and kind not in TYPE:
            continue
        if path is None or path == tu_path.name:
            rel = tu
        else:
            rel = rel_of(tu_path.parent, path)
        if rel is None:
            continue
        is_def = what == "indexDeclaration" and "isDef: 1" in line
        if what == "indexDeclaration" and not is_def:
            continue                     # a prototype or forward declaration: neither the definition nor a use
        if "isImplicit: 1" in line:
            continue
        rows.append((rel, int(ln), int(col), kind, name, usr, is_def))
    return rows


TOKLOC = re.compile(r"Loc=<(.+?):(\d+):(\d+)")
SPELL = re.compile(r"<Spelling=(.+?):(\d+):(\d+)>")


def active(tu: str):
    """The (file, line, column) places the compiler reads a token from: a token's own place, and for a token a macro
    produced, both where the macro was used and where the token is written. A name inside an #if branch the
    preprocessor skips, or inside the arguments of a macro that drops them (an assertion in a release build), is at
    none of them."""
    tu_path = repo / tu
    cmd = [args.clang, "-fsyntax-only", "-Xclang", "-dump-tokens", tu_path.name] + list(args.clang_args)
    err = subprocess.run(cmd, cwd=tu_path.parent, capture_output=True, text=True, errors="replace").stderr  # nosec B603 - benchmark script, fixed tool
    seen = set()
    for line in err.splitlines():
        if "Loc=</usr/" in line and "Spelling=" not in line:
            continue                     # a token of a system header
        for rx in (TOKLOC, SPELL):
            m = rx.search(line)
            if m:
                path = m.group(1)
                rel = tu if path == tu_path.name else rel_of(tu_path.parent, path)
                if rel is not None:
                    seen.add((rel, int(m.group(2)), int(m.group(3))))
    return seen


tus = []
for g in args.tu:
    tus.extend(sorted(Path(p).relative_to(repo).as_posix() for p in glob.glob(str(repo / g), recursive=True)))
tus = [t for t in dict.fromkeys(tus) if t not in set(args.exclude)]
with ThreadPoolExecutor(max_workers=8) as ex:
    results = list(ex.map(index, tus))

occ = {}
for rows in results:
    for rel, ln, col, kind, name, usr, is_def in rows:
        ns = re.sub(r"[^A-Za-z0-9_]", "_", usr)
        suffix = "()." if kind in FN else "#"
        sym = f"clang c {args.project} 0 {ns}/{name or '_'}{suffix}"
        occ[(rel, ln, col, sym)] = is_def or occ.get((rel, ln, col, sym), False)

docs = {}
for (rel, ln, col, sym), is_def in occ.items():
    docs.setdefault(rel, []).append((ln, col, sym, is_def))
index_pb = scip_pb2.Index()
for rel, items in sorted(docs.items()):
    d = index_pb.documents.add()
    d.relative_path = rel
    for ln, col, sym, is_def in sorted(items):
        o = d.occurrences.add()
        o.range.extend([ln - 1, col - 1, col - 1])
        o.symbol = sym
        o.symbol_roles = 1 if is_def else 0
open(args.out, "wb").write(index_pb.SerializeToString())
if args.active_out:
    with ThreadPoolExecutor(max_workers=8) as ex:
        lines = {}
        for seen in ex.map(active, tus):
            for rel, ln, col in seen:
                lines.setdefault(rel, {}).setdefault(ln, set()).add(col - 1)    # 0-based, as edges count columns
    import json
    json.dump({k: {str(ln): sorted(cols) for ln, cols in sorted(v.items())} for k, v in sorted(lines.items())},
              open(args.active_out, "w"))
n_def = sum(1 for v in occ.values() if v)
print(f"{len(tus)} translation units, {len(docs)} files, {n_def} definitions, {len(occ) - n_def} references")
