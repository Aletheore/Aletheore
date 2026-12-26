"""Gates 1, 2 and 5 for reference edges (STEP4-DESIGN.md): the call graph is frozen, default answers do not change, and
what the new edges cost.

Run from src/ with the version under test first on PYTHONPATH:

  gate_frozen_edges.py snapshot COPY OUT.json [N] [SEED]   scan COPY (fresh) and record digests, timings, sampled answers
  gate_frozen_edges.py compare BEFORE.json AFTER.json      what changed between two snapshots

A snapshot holds: air.json (minus its timestamps) and its call-graph section as digests; the index's `calls` and
`imports` rows and its symbols as digests; graph.db size; scan seconds; and, for N sampled symbols, the default answers of
explain, neighbors (both directions), path, usages, change_impact and tests-for. Keys the reference edges add
(explain's referenced_by/references, impact's referenced_by, tests-for's via_references, usages' references*) are kept
apart, so the comparison checks that everything that was there before is still there unchanged.
"""
import hashlib
import json
import os
import random
import shutil
import sqlite3
import subprocess  # nosec B404 - benchmark script
import sys
import time
from pathlib import Path

CLI = [sys.executable, "-c", "from aletheore.cli import app; app()"]
FLAGS = ["--yes", "--no-check-vulnerabilities", "--no-scan-git-history", "--no-check-licenses", "--no-map-schema",
         "--no-map-endpoints", "--no-check-static-analysis"]
NEW_KEYS = {"explain": ("referenced_by", "references"), "impact": ("referenced_by",), "tests_for": ("via_references",)}


def sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def scan(copy: Path) -> float:
    shutil.rmtree(copy / ".aletheore", ignore_errors=True)
    t = time.time()
    subprocess.run([*CLI, "scan", str(copy), *FLAGS], check=True, capture_output=True)  # nosec B603 - fixed arguments
    return round(time.time() - t, 2)


def split(d: dict, keys) -> tuple[dict, dict]:
    return {k: v for k, v in d.items() if k not in keys}, {k: d[k] for k in keys if k in d}


def answer(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as e:  # noqa: BLE001 - an error is an answer too, and must match
        return {"error": f"{type(e).__name__}: {e}"}


def snapshot(copy: Path, out: Path, n: int, seed: int) -> None:
    from aletheore.change_impact import change_impact
    from aletheore.code_graph import queries
    from aletheore.code_graph.store import SQLiteCodeGraphStore, default_code_graph_path
    from aletheore.tests_for import tests_for_data
    from aletheore.usages import usages_data

    seconds = scan(copy)
    air = json.loads((copy / ".aletheore" / "air.json").read_text())
    db = default_code_graph_path(copy)
    con = sqlite3.connect(db)
    raw = {k: con.execute("SELECT src_id, src_path, dst_id, dst_path, dst_name, kind, confidence, line, col, src_name,"
                                  " dst_line FROM code_edges WHERE kind = ?", (k,)).fetchall() for k in ("calls", "imports")}
    rows = {k: sorted(map(repr, v)) for k, v in raw.items()}
    symbols = sorted(con.execute("SELECT * FROM code_symbols").fetchall(), key=repr)
    by_kind = dict(con.execute("SELECT kind, COUNT(*) FROM code_edges GROUP BY kind").fetchall())
    files = sorted(r[0] for r in con.execute("SELECT path FROM code_files"))
    called = sorted({r[2] for r in raw["calls"] if r[2]} | {r[0] for r in raw["calls"]})
    con.close()
    rnd = random.Random(seed)  # nosec B311 - benchmark sampling, not security
    sample = sorted(rnd.sample(called, min(n, len(called))))
    st = SQLiteCodeGraphStore(db, read_only=True)
    answers, added = {}, {}
    try:
        for sid in sample:
            sym = st.symbol(sid)
            ex, ex_new = split(queries.explain(st, sym), NEW_KEYS["explain"])
            down = queries.neighbors(st, sid, 2, "down")
            up = queries.neighbors(st, sid, 2, "up")
            reach = sorted(i for lvl in down.get("levels", []) for i in (lvl.get("ids") or [x["id"] for x in lvl.get("nodes", [])]))
            path = queries.find_path(st, sid, reach[-1]) if reach else None
            answers[sid] = {"explain": ex, "down": down, "up": up, "path": path}
            added[sid] = {"explain": ex_new}
    finally:
        st.close()
    for sid in sample[: n // 2]:
        row = next(s for s in symbols if s[0] == sid)
        target = f"{row[1]}:{row[3]}"
        imp, imp_new = split(answer(change_impact, air, copy, targets=[target]), NEW_KEYS["impact"])
        use = answer(usages_data, air, copy, row[2])
        use_old = {**use, "groups": [{k: v for k, v in g.items() if not k.startswith("references")} for g in use.get("groups", [])]} \
            if "groups" in use else use
        answers[sid] |= {"impact": imp, "usages_calls": {k: v for k, v in use_old.items() if k not in ("remainder", "counts")},
                         "usages_remainder": use.get("remainder")}
        added[sid] |= {"impact": imp_new, "usages_refs": [{k: v for k, v in g.items() if k.startswith("references")}
                                                         for g in use.get("groups", [])]}
    for f in rnd.sample(files, min(n // 2, len(files))):
        tf, tf_new = split(answer(tests_for_data, air, copy, f), NEW_KEYS["tests_for"])
        tf.pop("coverage", None)
        answers[f"tests_for:{f}"] = tf
        added[f"tests_for:{f}"] = tf_new
    rest = {k: v for k, v in air.items() if k not in ("scanned_at", "scan_state")}
    out.write_text(json.dumps({
        "repo": str(copy), "scan_seconds": seconds, "graph_db_bytes": os.path.getsize(db), "edges_by_kind": by_kind,
        "air_json_sha": sha(rest), "call_graph_section_sha": sha(air["repository"].get("call_graph")),
        "index_calls_sha": sha(rows["calls"]), "index_imports_sha": sha(rows["imports"]), "index_symbols_sha": sha(symbols), "index_symbol_ids": [r[0] for r in symbols],
        "answers": answers, "added": added,
    }, indent=1, sort_keys=True, default=str))
    print(out, seconds, "s")


def compare(a: Path, b: Path) -> None:
    before, after = json.loads(a.read_text()), json.loads(b.read_text())
    same = {k: before[k] == after[k] for k in ("air_json_sha", "call_graph_section_sha", "index_calls_sha",
                                               "index_imports_sha", "index_symbols_sha")}
    sb, sa = set(before.get("index_symbol_ids", [])), set(after.get("index_symbol_ids", []))
    added_symbols = sorted(sa - sb)
    diffs, remainder_moved, remainder_other = [], 0, []
    for key, ans in before["answers"].items():
        new = after["answers"].get(key)
        for part, value in ans.items():
            if part == "usages_remainder" and value and new.get(part):
                gone = {(h["path"], h["line"]) for h in value["hits"]} - {(h["path"], h["line"]) for h in new[part]["hits"]}
                refs = {(r["path"], r["line"]) for g in after["added"][key].get("usages_refs", []) for r in (g.get("references") or [])}
                remainder_moved += len(gone & refs)
                remainder_other += sorted(gone - refs)
                continue
            if json.dumps(value, sort_keys=True) != json.dumps(new.get(part), sort_keys=True):
                diffs.append(f"{key} {part}")
    added = sum(1 for v in after["added"].values() for x in v.values() if x and any(x.values() if isinstance(x, dict) else x))
    print(json.dumps({
        "identical": same,
        "symbols_removed": len(sb - sa),
        "symbols_added": len(added_symbols),
        "symbols_added_not_module_rows": [x for x in added_symbols if not x.endswith("::<module>")],
        "answers_compared": sum(len(v) for v in before["answers"].values()),
        "answers_changed": diffs,
        "usages_textual_hits_now_listed_as_references": remainder_moved,
        "usages_textual_hits_gone_for_another_reason": remainder_other,
        "answers_with_new_reference_keys": added,
        "scan_seconds": [before["scan_seconds"], after["scan_seconds"]],
        "graph_db_bytes": [before["graph_db_bytes"], after["graph_db_bytes"]],
        "edges_by_kind_after": after["edges_by_kind"],
    }, indent=1))


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    if cmd == "snapshot":
        snapshot(Path(args[0]), Path(args[1]), int(args[2]) if len(args) > 2 else 40, int(args[3]) if len(args) > 3 else 7)
    else:
        compare(Path(args[0]), Path(args[1]))
