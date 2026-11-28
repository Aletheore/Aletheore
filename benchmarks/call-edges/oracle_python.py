"""Ground truth for Python call edges from jedi `goto` (an independent type-inference engine).

usage: oracle_python.py <repo> <out.json>
For every call expression inside a function body of every scanned .py file, ask jedi where the
callee name resolves. Targets outside the repo are dropped (external).
"""
import json, re, sys
from multiprocessing import Pool
from pathlib import Path

import jedi
from tree_sitter import Parser

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.scanner import graph as g  # file walk + parser only, no call logic

REPO = None

def init(r):
    global REPO
    REPO = r

def _sites(path):
    src = path.read_bytes()
    root = Parser(g.PY_LANGUAGE).parse(src).root_node
    out = []
    def walk(n, in_func):
        if n.type == "function_definition":
            in_func = True
        if n.type == "call" and in_func:
            fn = n.child_by_field_name("function")
            if fn is not None:
                nm = fn.child_by_field_name("attribute") if fn.type == "attribute" else fn
                if nm is not None and nm.type == "identifier":
                    out.append((nm.start_point[0] + 1, nm.start_point[1]))
        for c in n.children:
            walk(c, in_func)
    walk(root, False)
    return src.decode(errors="ignore"), out

def work(path_str):
    path = Path(path_str)
    try:
        code, sites = _sites(path)
    except Exception:
        return []
    project = jedi.Project(REPO, sys_path=[str(r) for r in g._python_source_roots(REPO)] + [q for q in sys.path if 'site-packages' not in q and q])
    script = jedi.Script(code=code, path=path, project=project)
    rel = str(path.relative_to(REPO))
    res = []
    for line, col in sites:
        try:
            defs = script.goto(line, col, follow_imports=True)
        except Exception:
            continue
        targets = []
        settled = []
        for d in defs:
            # goto can stop at an import-bound name (e.g. a package __init__ with a .pyi twin); chase it.
            for _ in range(3):
                try:
                    nxt = d.goto(follow_imports=True, prefer_stubs=False)
                except Exception:
                    break
                if len(nxt) != 1 or (nxt[0].module_path, nxt[0].line) == (d.module_path, d.line):
                    break
                d = nxt[0]
            settled.append(d)
        # A goto result that is not a def/class line is an import-bound alias; use jedi's inference there.
        def is_def(d):
            try:
                text = Path(d.module_path).read_text(errors="ignore").splitlines()[d.line - 1]
            except Exception:
                return True
            return bool(re.match(r"\s*(async\s+def|def|class)\b", text))
        if settled and not all(is_def(d) for d in settled):
            try:
                settled = script.infer(line, col, only_stubs=False, prefer_stubs=False)
            except Exception:
                settled = []
        for d in settled:
            mp = d.module_path
            if mp is None:
                continue
            try:
                r = str(Path(mp).resolve().relative_to(REPO))
            except ValueError:
                continue
            owner = d.parent()
            targets.append([r, d.line, d.type, d.name, owner.name if owner and owner.type == "class" else None])
        res.append({"file": rel, "line": line, "col": col, "targets": targets})
    return res

if __name__ == "__main__":
    REPO = Path(sys.argv[1]).resolve()
    files = [str(p) for p in g._iter_source_files(REPO) if p.suffix == ".py"]
    with Pool(8, initializer=init, initargs=(REPO,)) as pool:
        out = [x for chunk in pool.imap_unordered(work, files, chunksize=2) for x in chunk]
    json.dump(out, open(sys.argv[2], "w"))
    print(len(out), "call sites;", sum(1 for x in out if x["targets"]), "resolve in-repo")
