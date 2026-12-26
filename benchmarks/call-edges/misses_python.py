"""usage: misses_python.py <repo> <truth.json> [N]  -- sample oracle edges we did not emit, with the call's source text."""
import json, sys, collections, random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.call_edges import build_call_graph
repo = Path(sys.argv[1]).resolve(); truth = json.load(open(sys.argv[2])); n = int(sys.argv[3]) if len(sys.argv) > 3 else 25
g = build_call_graph(repo)
have = {(e.caller_file, e.line, e.col) for e in g.edges}
miss = [s for s in truth if (s["file"], s["line"], s["col"]) not in have and any(t[2] in ("function", "class") for t in s["targets"])]
random.seed(2)
cache = {}
shapes = collections.Counter()
rows = []
for s in miss:
    lines = cache.setdefault(s["file"], (repo / s["file"]).read_text(errors="ignore").splitlines())
    text = lines[s["line"] - 1].strip()
    col = s["col"]
    full = lines[s["line"] - 1]
    pre = full[:col].rstrip()
    shape = "bare" if not pre.endswith(".") else ("self.x." if "self." in pre[-40:] and pre.count(".") >= 2 else ("self." if pre.endswith("self.") else "obj."))
    shapes[shape] += 1
    rows.append((s, text, shape))
print(len(miss), "missed;", dict(shapes))
for s, text, shape in random.sample(rows, min(n, len(rows))):
    t = s["targets"][0]
    print(f"[{shape}] {s['file']}:{s['line']}  {text[:90]}   -> {t[0]}:{t[1]} {t[3]}")
