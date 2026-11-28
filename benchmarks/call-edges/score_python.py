"""usage: score_python.py <repo> <truth.json> [--show N]   precision/recall of call edges vs jedi truth."""
import json, sys, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.call_edges import build_call_graph

repo, truth_path = Path(sys.argv[1]).resolve(), sys.argv[2]
show = int(sys.argv[sys.argv.index("--show") + 1]) if "--show" in sys.argv else 0
truth = json.load(open(truth_path))
by_line = collections.defaultdict(list)
for site in truth:
    for t in site["targets"]:
        if t[2] in ("function", "class") and not t[0].endswith(".pyi"):  # stub-only targets are not judged
            by_line[(site["file"], site["line"], site["col"])].append(t)

def matches(edge, targets):
    cls = edge.callee.split(".")[0] if edge.callee.endswith(".__init__") else None
    for rel, line, typ, name, owner in targets:
        if rel == edge.callee_file and line == edge.callee_line:
            return True
        if cls and typ == "class" and name == cls and rel == edge.callee_file:
            return True
    return False

g = build_call_graph(repo)
mine = collections.defaultdict(set)
for e in g.edges:
    mine[(e.caller_file, e.line, e.col)].add(e)
tp = fp = 0
bad = []
per_conf = collections.Counter(), collections.Counter()
for key, edges in mine.items():
    targets = by_line.get(key, [])
    for e in edges:
        if not targets:
            # jedi saw no in-repo function/class target here: unscored, not a proven miss
            per_conf[1][e.confidence + ":unjudged"] += 1
            continue
        if matches(e, targets):
            tp += 1; per_conf[0][e.confidence] += 1
        else:
            fp += 1; per_conf[1][e.confidence] += 1; bad.append((e, targets))
truth_pairs = sum(len({(t[0], t[1]) for t in ts}) for ts in by_line.values())
hit = 0
for key, ts in by_line.items():
    for t in {(x[0], x[1]): x for x in ts}.values():
        if any(matches(e, [t]) for e in mine.get(key, ())):
            hit += 1
judged = tp + fp
print(f"{repo.name}: edges {len(g.edges)}  judged {judged}  precision {tp/max(judged,1):.3f}  recall {hit/max(truth_pairs,1):.3f} ({hit}/{truth_pairs})")
print("  correct by confidence", dict(per_conf[0]), " wrong/unjudged", dict(per_conf[1]))
for e, ts in bad[:show]:
    print("  WRONG", e.caller_file, e.line, e.caller, "->", e.callee_file, e.callee, e.callee_line, "| oracle:", [(t[0], t[1], t[3]) for t in ts][:3])
