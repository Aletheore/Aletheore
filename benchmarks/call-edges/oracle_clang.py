"""Ground truth for C/C++ call edges from libclang (pip install libclang).

usage: oracle_clang.py <repo> <out.json> [c|cpp]
Every CALL_EXPR whose callee is a function, method or constructor gets the full set of in-repo locations of that entity
(matched by clang USR, so a prototype in a header and its definition in a .c file are the same target).
"""
import json, os, subprocess, sys
from multiprocessing import Pool
from pathlib import Path

import clang.cindex as ci

repo = Path(sys.argv[1]).resolve()
out_path = sys.argv[2]
lang = sys.argv[3] if len(sys.argv) > 3 else "c"
SDK = subprocess.run(["xcrun", "--show-sdk-path"], capture_output=True, text=True).stdout.strip()
SKIP = {".git", "build", "cmake-build-debug", "node_modules", "third_party", "thirdparty", "vendor", "deps", "docs", "doc"}
exts = {".c"} if lang == "c" else {".cc", ".cpp", ".cxx"}
hexts = {".h"} if lang == "c" else {".h", ".hpp", ".hh", ".hxx"}
files, hdirs = [], set()
for dp, dn, fn in os.walk(repo):
    dn[:] = [d for d in dn if d not in SKIP and not d.startswith(".")]
    for f in fn:
        p = Path(dp) / f
        if p.suffix in exts:
            files.append(p)
        if p.suffix in hexts:
            hdirs.add(dp)
if lang == "cpp":
    files += [Path(dp) / f for dp, _, fn in os.walk(repo) for f in fn if Path(f).suffix in {".hpp", ".hh", ".hxx"} and not any(s in Path(dp).parts for s in SKIP)]
ARGS = ["-isysroot", SDK, "-w", "-ferror-limit=0", "-I", str(repo)] + [a for d in sorted(hdirs) for a in ("-I", d)]
if lang == "cpp":
    ARGS += ["-x", "c++", "-std=c++17"]
else:
    ARGS += ["-x", "c", "-std=gnu11"]
FN_KINDS = {ci.CursorKind.FUNCTION_DECL, ci.CursorKind.CXX_METHOD, ci.CursorKind.CONSTRUCTOR, ci.CursorKind.FUNCTION_TEMPLATE, ci.CursorKind.DESTRUCTOR, ci.CursorKind.CONVERSION_FUNCTION}

def inrepo(f):
    try:
        return f is not None and Path(f.name).resolve().is_relative_to(repo)
    except Exception:
        return False

def work(path):
    idx = ci.Index.create()
    try:
        tu = idx.parse(str(path), args=ARGS + ([] if path.suffix not in {".h", ".hpp"} else []))
    except ci.TranslationUnitLoadError:
        return [], []
    sites, defs = [], []
    stack = [tu.cursor]
    while stack:
        c = stack.pop()
        try:
            kind = c.kind
        except ValueError:
            try:
                stack.extend(c.get_children())
            except Exception:
                pass
            continue
        loc = c.location
        if kind in FN_KINDS and inrepo(loc.file):
            u = c.get_usr()
            if u:
                defs.append((u, str(Path(loc.file.name).resolve().relative_to(repo)), loc.line, c.is_definition()))
        if kind == ci.CursorKind.CALL_EXPR and inrepo(loc.file):
            r = c.referenced
            try:
                rk = r.kind if r is not None else None
            except ValueError:
                rk = None
            if rk in FN_KINDS:
                line, col = loc.line, loc.column - 1
                if lang == "cpp":
                    # a C++ call's location is the start of the whole expression; the callee name is the last
                    # `name (` (or `name <`) at paren depth 0 inside its extent
                    depth, best = 0, None
                    toks = list(c.get_tokens())
                    for i, tk in enumerate(toks):
                        sp = tk.spelling
                        if sp in ("(", "[", "{"):
                            depth += 1
                        elif sp in (")", "]", "}"):
                            depth -= 1
                        elif depth == 0 and sp == r.spelling and i + 1 < len(toks) and toks[i + 1].spelling in ("(", "<"):
                            best = tk
                    if best is None:
                        continue
                    line, col = best.location.line, best.location.column - 1
                sites.append((str(Path(loc.file.name).resolve().relative_to(repo)), line, col, r.get_usr()))
        stack.extend(c.get_children())
    return sites, defs

if __name__ == "__main__":
    with Pool(8) as pool:
        res = pool.map(work, sorted(files), chunksize=1)
    usr_locs, sites = {}, set()
    for s, d in res:
        sites.update(s)
        for u, f, l, _ in d:
            usr_locs.setdefault(u, set()).add((f, l))
    out = []
    for f, l, c, u in sorted(sites):
        out.append({"file": f, "line": l, "col": c, "targets": [[tf, tl, "function"] for tf, tl in sorted(usr_locs.get(u, ()))]})
    json.dump(out, open(out_path, "w"))
    print(len(out), "call sites;", sum(1 for x in out if x["targets"]), "resolve in-repo")
