"""Gates for the code graph index. Run from src/ with the worktree on PYTHONPATH.

  gates.py prepare REPO COPY             copy a repo's sources and .git, no .aletheore
  gates.py scan COPY [--no-store]        scan COPY with the quick flag set; prints wall seconds
  gates.py edges COPY                    gate 2: stored edges == uncapped call graph mapped the same way, symbols == scan symbols
  gates.py query COPY SYMBOL [TARGET]    gate 4: explain / path wall time cold and warm, vs loading air.json
  gates.py paths COPY N SEED             gate 5: print N seeded path answers with hop lines for hand checking
  gates.py same-evidence COPY            gate 1: air.json identical with and without the store (minus timestamps)
"""
import hashlib
import json
import os
import random
import shutil
import statistics
import subprocess  # nosec B404 - benchmark script
import sys
import time
from pathlib import Path

CLI = [sys.executable, "-c", "from aletheore.cli import app; app()"]
FLAGS = ["--yes", "--no-check-vulnerabilities", "--no-scan-git-history", "--no-check-licenses", "--no-map-schema",
         "--no-map-endpoints", "--no-check-static-analysis"]


def scan(copy: Path, store: bool = True, endpoints: bool = False) -> float:
    env = dict(os.environ)
    if not store:
        env["ALETHEORE_NO_CODE_GRAPH"] = "1"
    t = time.time()
    subprocess.run([*CLI, "scan", str(copy), *[f for f in FLAGS if not (endpoints and f == "--no-map-endpoints")]], env=env, check=True, capture_output=True)  # nosec B603 B607 - benchmark script, fixed arguments
    return time.time() - t


def digest(rows) -> str:
    return hashlib.sha256("\n".join(sorted(map(repr, rows))).encode()).hexdigest()


def main() -> None:
    cmd, *a = sys.argv[1:]
    if cmd == "prepare":
        src, dst = Path(a[0]), Path(a[1])
        lean = [x for pat in ("locale", "*.po", "*.pot", "*.png", "*.svg", "*.jpg", "*.json", "*.csv", "*.mo", "*.woff*", "*.ttf")
                for x in ("--exclude", pat)] if "--lean" in a else []  # data and translation files: no symbols, no edges
        subprocess.run(["rsync", "-a", "--exclude", ".aletheore*", "--exclude", "graphify-out", *lean, f"{src}/", f"{dst}/"], check=True)  # nosec B603 B607 - benchmark script, fixed arguments
    elif cmd == "scan":
        copy = Path(a[0])
        shutil.rmtree(copy / ".aletheore", ignore_errors=True)
        print(f"{scan(copy, '--no-store' not in a, '--endpoints' in a):.1f}s")
    elif cmd == "edges":
        from aletheore.call_edges.store import build_call_section
        from aletheore.code_graph.build import build_rows
        from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path

        copy = Path(a[0])
        ev = json.loads((copy / ".aletheore" / "air.json").read_text())
        section, graph = build_call_section(copy, None)
        mods = ev["repository"]["modules"]
        rows = build_rows(mods, graph)
        st = SQLiteCodeGraphStore(default_code_graph_path(copy))
        stored = list(st._conn.execute("SELECT src_id, dst_id, dst_path, dst_name, kind, confidence, line, col, src_name, dst_line FROM code_edges"))
        want = [(e.src_id, e.dst_id, e.dst_path, e.dst_name, e.kind, e.confidence, e.line, e.col, e.src_name, e.dst_line) for e in rows.edges]
        sym_store = list(st._conn.execute("SELECT id, path, name, kind, start_line, end_line FROM code_symbols"))
        fn = sum(len(m["symbols"]["functions"]) + len(m["symbols"]["classes"]) for m in mods)
        n_mod = sum(1 for s in sym_store if s[3] == "module")
        unresolved = sum(1 for e in stored if e[1] is None)
        print(json.dumps({"graph_edges": len(graph.edges), "stored_edges": len(stored), "air_json_edges": len(ev["repository"]["call_graph"]["edges"]),
                          "air_truncated": ev["repository"]["call_graph"]["truncated"], "edge_digest_equal": digest(stored) == digest(want),
                          "scan_symbols": fn, "stored_symbols_excl_module": len(sym_store) - n_mod, "module_symbols": n_mod,
                          "edges_to_unstored_symbol": unresolved}, indent=1))
    elif cmd == "query":
        copy, sym = Path(a[0]), a[1]
        target = a[2] if len(a) > 2 else None
        out = {}
        for name, argv in (("explain", ["explain", sym, str(copy)]), ("path", ["path", sym, target, str(copy)] if target else None)):
            if argv is None:
                continue
            times = []
            for _ in range(21):
                t = time.time()
                subprocess.run([*CLI, *argv], check=True, capture_output=True)  # nosec B603 B607 - benchmark script, fixed arguments
                times.append(time.time() - t)
            out[name] = {"cold_first": round(times[0], 3), "warm_median": round(statistics.median(times[1:]), 3)}
        t = time.time()
        from aletheore.call_edges.store import stored_edges

        ev = json.loads((copy / ".aletheore" / "air.json").read_text())
        stored_edges(ev["repository"]["call_graph"])
        out["load_air_json_and_decode_edges"] = round(time.time() - t, 3)
        print(json.dumps(out, indent=1))
    elif cmd == "paths":
        from aletheore.code_graph import queries
        from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path

        copy, n, seed = Path(a[0]), int(a[1]), int(a[2])
        st = SQLiteCodeGraphStore(default_code_graph_path(copy))
        rng = random.Random(seed)  # nosec B311 - benchmark sampling, not security
        srcs = [r[0] for r in st._conn.execute("SELECT DISTINCT src_id FROM code_edges WHERE dst_id IS NOT NULL")]
        shown = 0
        while shown < n:
            s = rng.choice(srcs)
            # walk a few random edges forward to pick a reachable target
            cur, hops = s, rng.randint(2, 4)
            for _ in range(hops):
                nxt = [e.dst_id for e in st.edges_from([cur]) if e.dst_id and e.dst_id != cur]
                if not nxt:
                    break
                cur = rng.choice(nxt)
            if cur == s:
                continue
            r = queries.find_path(st, s, cur)
            print(f"\n#{shown + 1} {s} -> {cur}: found={r['found']} hops={len(r['hops'])}")
            for h in r["hops"]:
                line = (copy / h["path"]).read_text(errors="replace").splitlines()[h["line"] - 1].strip()
                print(f"  {h['src']} -> {h['dst']} [{h['confidence']}] {h['path']}:{h['line']}: {line}")
            shown += 1
    elif cmd == "kill":
        # gate 6: SIGKILL a writer mid-transaction; the previous graph must still read back whole
        from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path

        copy = Path(a[0])
        db = default_code_graph_path(copy)
        st = SQLiteCodeGraphStore(db)
        before = (st.counts(), st.meta())
        st.close()
        child = (
            "import os, signal, sys\nfrom pathlib import Path\n"
            "from aletheore.code_graph.store import SQLiteCodeGraphStore\n"
            "from aletheore.code_graph.model import CodeGraphRows, GraphMeta, SymbolRow\n"
            f"st = SQLiteCodeGraphStore(Path({str(db)!r}))\n"
            "real = st._conn\n"
            "class K:\n"
            "    def __getattr__(self, n): return getattr(real, n)\n"
            "    def executemany(self, sql, rows):\n"
            "        r = real.executemany(sql, rows)\n"
            "        if sql.lstrip().startswith('INSERT INTO code_symbols'): os.kill(os.getpid(), signal.SIGKILL)\n"
            "        return r\n"
            "st._conn = K()\n"
            "rows = CodeGraphRows({f'new{i}.py': ('python', 'x') for i in range(50)},"
            " [SymbolRow(f'new{i}.py::f', f'new{i}.py', 'f', 'f', 'function', 1, 2, True) for i in range(50)], [])\n"
            "st.apply(rows, GraphMeta('2099', None, 'x', 2))\n"
        )
        r = subprocess.run([sys.executable, "-c", child])  # nosec B603 B607 - benchmark script, fixed arguments
        st = SQLiteCodeGraphStore(db)
        ok = (st.counts(), st.meta()) == before
        con = st._conn.execute("PRAGMA integrity_check").fetchone()[0]
        print(json.dumps({"child_exit": r.returncode, "previous_graph_intact": ok, "integrity_check": con}))
    elif cmd == "same-evidence":
        copy = Path(a[0])

        def evid():
            d = json.loads((copy / ".aletheore" / "air.json").read_text())
            d.pop("scanned_at", None)
            return json.dumps(d, sort_keys=True)

        shutil.rmtree(copy / ".aletheore", ignore_errors=True)
        scan(copy, True)
        with_store = evid()
        shutil.rmtree(copy / ".aletheore", ignore_errors=True)
        scan(copy, False)
        print("identical" if with_store == evid() else "DIFFERENT")


main()
