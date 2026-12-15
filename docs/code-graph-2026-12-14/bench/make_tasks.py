"""Pick tasks and reference answers for FastAPI and ERPNext from the scan's own data (equal in both arms: gates showed
the index and air.json answers identical, so the reference favours neither arm). This measures cost, latency and
agreement with the scan, not truth about the code."""
import json, sys
from pathlib import Path

S = "/private/tmp/claude-501/s/193838886750/scratchpad"
sys.path.insert(0, "/Users/arihantkaul/dev/aletheore-wt-usages-index/src")
from aletheore.call_edges.query import calls_from_index
from aletheore.evidence import load_evidence_file

tasks = []
for name in ("fastapi", "erpnext"):
    repo = Path(f"{S}/cg/{name}")
    ev = load_evidence_file(repo / ".aletheore" / "air.json")
    mods = {m["path"]: m for m in ev["repository"]["modules"]}
    # functions with a handful of callers from distinct non-test files
    cands = []
    for p, m in mods.items():
        if "test" in p or "docs_src" in p:
            continue
        for f in m["symbols"]["functions"][:6]:
            r = calls_from_index(repo, p, f["name"])
            files = sorted({c["from"].rsplit(":", 1)[0] for c in r["callers"]})
            if 3 <= len(files) <= 12:
                cands.append((p, f["name"], files, r))
    cands.sort(key=lambda c: (-len(c[2]), c[0], c[1]))
    step = max(1, len(cands) // 6)
    picks = cands[::step][:6]
    for i, (p, fn, files, r) in enumerate(picks[:3]):
        tasks.append({"repo": name, "id": f"{name}-callers-{i}", "kind": "paths",
                      "q": f"Which files contain calls to the function {fn} defined in {p}? List every file path.", "ref": files})
    for i, (p, fn, files, r) in enumerate(picks[3:5]):
        callees = sorted({c["callee"] for c in r["callees"]})
        full = calls_from_index(repo, p, fn)
        callees = sorted({c["callee"] for c in full["callees"]})
        if len(callees) >= 2:
            tasks.append({"repo": name, "id": f"{name}-callees-{i}", "kind": "names",
                          "q": f"Which functions does {fn} in {p} call? List their names.", "ref": callees})
    # dependents of a mid-popular module
    pop = sorted(((len(m["imported_by"]), p) for p, m in mods.items() if 3 <= len(m["imported_by"]) <= 15), reverse=True)
    if pop:
        _, p = pop[len(pop) // 3]
        tasks.append({"repo": name, "id": f"{name}-dependents", "kind": "paths",
                      "q": f"Which files import the module {p}? List every file path.", "ref": sorted(mods[p]["imported_by"])})
    hot = [h["path"] for h in ev["git"].get("hotspots", [])][:5]
    if hot:
        tasks.append({"repo": name, "id": f"{name}-hotspots", "kind": "paths",
                      "q": "Which 5 files are the top hotspots by risk score in this repository? List their paths.", "ref": hot})
    dead = [d["path"] for d in ev["repository"]["dead_code"]["unreachable_modules"]]
    if dead:
        tasks.append({"repo": name, "id": f"{name}-deadcode", "kind": "paths-any",
                      "q": "List 5 modules that the scan reports as unreachable (no other module imports them). Paths only.", "ref": dead})
Path(f"{S}/bench/tasks.json").write_text(json.dumps(tasks, indent=1))
for t in tasks:
    print(t["id"], t["kind"], len(t["ref"]), "|", t["q"][:90])
