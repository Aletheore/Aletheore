"""Go route calls whose path is a raw string or holds an escape, and what the scanner lists for them (see RESULTS.md, "Go
paths that are not a plain string").

A grep finds the route calls of that shape in a project's Go source, without the scanner. Each call is then looked up in the scanner's
output by file and line. The projects are pinned in rules-evidence-pins.txt and cloned into ~/dev/rules-evidence/<name>.

    python go_string_literals.py                  # every project
    python go_string_literals.py istio_istio      # some
    python go_string_literals.py -v               # and each call that is not listed, or is listed cut
    python go_string_literals.py --src DIR        # with the scanner of another checkout's src/, for the "before" numbers
"""
import re
import sys
from pathlib import Path

args = sys.argv[1:]
if "--src" in args and args.index("--src") + 1 == len(args):
    sys.exit("--src needs a directory: the src/ of another checkout")
src = Path(args[args.index("--src") + 1]) if "--src" in args else Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(src))
from aletheore.endpoints import map_api_endpoints

ROOT = Path.home() / "dev/rules-evidence"
# go-httpbin and quickpizza were read while writing the fix; the other seven were scored once before any of their code was read
PROJECTS = ["ahmetb_go-httpbin", "grafana_quickpizza", "open-horizon_anax", "CMSgov_bcda-app", "wavesplatform_gowaves",
            "movsb_taoblog", "jmoiron_monet", "arvados_arvados", "istio_istio"]
CALL = r"\.(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|Any|Get|Post|Put|Patch|Delete|Head|Options|All|Handle|HandleFunc|Path|PathPrefix)\(\s*"
RAW = re.compile(CALL + r"`([^`]*)`")
QUOTED = re.compile(CALL + r'"((?:[^"\\\n]|\\.)*)"')


def calls(root: Path):
    """(file, line, "raw" | "escape", the literal as written) for each route call of the two shapes."""
    for path in sorted(root.rglob("*.go")):
        if "vendor" in path.parts or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(root).as_posix()
        for kind, pattern in (("raw", RAW), ("escape", QUOTED)):
            for match in pattern.finditer(text):
                before = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
                if "//" in before or (kind == "escape" and "\\" not in match.group(1)):
                    continue
                yield rel, text.count("\n", 0, match.start()) + 1, kind, match.group(1)


verbose = "-v" in args
PROJECTS = [name for name in PROJECTS if name in args] or PROJECTS
print(f"{'project':26s} {'routes':>6s} {'raw':>4s} {'listed':>6s} {'escape':>6s} {'whole':>5s} {'cut':>4s}")
for name in PROJECTS:
    root = ROOT / name
    if not root.exists():
        print(f"{name:26s} (missing)")
        continue
    endpoints = map_api_endpoints(root)["endpoints"]
    at: dict = {}
    for e in endpoints:
        at.setdefault((e["file"], e["line"]), []).append(e["path"])
    count = {"raw": 0, "listed": 0, "escape": 0, "whole": 0, "cut": 0}
    for rel, line, kind, literal in calls(root):
        paths = at.get((rel, line), [])
        count[kind] += 1
        cut = literal.split("\\", 1)[0]  # what is left of the path when it ends at its first escape
        if kind == "raw":
            verdict = "listed" if paths else None
        else:
            verdict = None if not paths else "cut" if cut and all(p.endswith(cut) for p in paths) else "whole"
        if verdict:
            count[verdict] += 1
        if verbose and verdict in (None, "cut"):
            print(f"    {verdict or 'not listed':10s} {rel}:{line} {literal!r} {paths}")
    print(f"{name:26s} {len(endpoints):6d} {count['raw']:4d} {count['listed']:6d} {count['escape']:6d} {count['whole']:5d} {count['cut']:4d}")
