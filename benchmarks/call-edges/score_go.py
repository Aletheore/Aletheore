"""usage: score_go.py <repo> <truth.json> [--show N] [--misses N]  precision/recall of Go call edges vs the Go type checker."""
import json, sys, collections, random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.call_edges import build_call_graph

repo, truth_path = Path(sys.argv[1]).resolve(), sys.argv[2]
arg = lambda k: int(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else 0
truth = json.load(open(truth_path))
tset = {(t["file"], t["line"], t["col"], t["callee_file"], t["callee_line"]) for t in truth}
tpos = {(t["file"], t["line"], t["col"]) for t in truth}
g = build_call_graph(repo, ["go"])
mine = {(e.caller_file, e.line, e.col, e.callee_file, e.callee_line): e for e in g.edges}
tp = [k for k in mine if k in tset]
fp = [k for k in mine if k not in tset]
# an emitted edge at a position the oracle never saw (callee outside build, generated, etc.) is unjudged
unj = [k for k in fp if k[:3] not in tpos]
wrong = [k for k in fp if k[:3] in tpos]
judged = len(tp) + len(wrong)
hit = sum(1 for k in tset if k in mine)
print(f"{repo.name}: edges {len(mine)} judged {judged} precision {len(tp)/max(judged,1):.3f} recall {hit/max(len(tset),1):.3f} ({hit}/{len(tset)}) unjudged {len(unj)}")
random.seed(3)
for k in random.sample(wrong, min(arg('--show'), len(wrong))):
    e = mine[k]; print("  WRONG", k[:3], e.caller, "->", e.callee_file, e.callee, e.callee_line, "| oracle:", [(t["callee_file"], t["callee_line"], t["name"]) for t in truth if (t["file"], t["line"], t["col"]) == k[:3]])
if arg('--misses'):
    miss = [t for t in tset if t not in mine]
    cache = {}
    for t in random.sample(miss, min(arg('--misses'), len(miss))):
        lines = cache.setdefault(t[0], (repo / t[0]).read_text(errors="ignore").splitlines())
        print("  MISS", t[0], t[1], lines[t[1] - 1].strip()[:100], "->", t[3], t[4])
