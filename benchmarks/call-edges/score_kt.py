"""usage: score_kt.py <repo> <truth.json> [--show N] [--misses N]  edges vs the the Kotlin compiler (K1)."""
import json, sys, collections, random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.call_edges import build_call_graph

repo, truth_path = Path(sys.argv[1]).resolve(), sys.argv[2]
arg = lambda k: int(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else 0
truth = json.load(open(truth_path))
by_pos = {}
for s in truth:
    if s["targets"]:
        by_pos[(s["file"], s["line"], s["col"])] = {(t[0], t[1]) for t in s["targets"]}
g = build_call_graph(repo, ["kotlin"])
mine = collections.defaultdict(set)
for e in g.edges:
    mine[(e.caller_file, e.line, e.col)].add((e.callee_file, e.callee_line, e))
tp = fp = unj = 0
bad = []
for pos, es in mine.items():
    tg = by_pos.get(pos)
    for cf, cl, e in es:
        if tg is None:
            unj += 1
        elif (cf, cl) in tg:
            tp += 1
        else:
            fp += 1; bad.append((pos, e, tg))
hit = sum(1 for pos, tg in by_pos.items() if any((cf, cl) in tg for cf, cl, _ in mine.get(pos, ())))
judged = tp + fp
print(f"{repo.name}: edges {len(g.edges)} judged {judged} precision {tp/max(judged,1):.3f} recall {hit/max(len(by_pos),1):.3f} ({hit}/{len(by_pos)}) unjudged {unj}")
random.seed(5)
for pos, e, tg in random.sample(bad, min(arg('--show'), len(bad))):
    line = (repo / pos[0]).read_text(errors="ignore").splitlines()[pos[1] - 1].strip()[:80]
    print("  WRONG", pos, line, "->", e.callee_file, e.callee, e.callee_line, "| oracle:", sorted(tg)[:2])
if arg('--misses'):
    miss = [p for p, tg in by_pos.items() if not any((cf, cl) in tg for cf, cl, _ in mine.get(p, ()))]
    for p in random.sample(miss, min(arg('--misses'), len(miss))):
        line = (repo / p[0]).read_text(errors="ignore").splitlines()[p[1] - 1].strip()[:90]
        print("  MISS", p[0], p[1], line, "->", sorted(by_pos[p])[:1])
