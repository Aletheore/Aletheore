"""Gin routes registered with `HEAD(..)`, `OPTIONS(..)` or `Handle("METHOD", ..)`, and what the scanner lists for them (see
RESULTS.md, "Gin routes beyond the five verb methods").

A grep finds, without the scanner, those calls in the files that import Gin: `.HEAD("/p", ..)`, `.OPTIONS("/p", ..)` and
`.Handle("GET", "/p", ..)` with the method written as a string, outside comments. Each call is then looked up in the scanner's
output by file, line and method. `as method` counts the routes whose path is only an upper-case word (`GET`, `PROPFIND`), which is
how net/http's matcher read `Handle("PROPFIND", "/p", h)`. The projects are pinned in rules-evidence-pins.txt and cloned into ~/dev/rules-evidence/<name>.

    python gin_route_methods.py                 # every project
    python gin_route_methods.py gotify_server
    python gin_route_methods.py -v              # and each call that is not listed
    python gin_route_methods.py --src DIR       # with the scanner of another checkout's src/, for the "before" numbers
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
# gotify and aptly were read while writing the fix; the other eight were scored once before any of their code was read
PROJECTS = ["gotify_server", "aptly-dev_aptly", "cloudreve_cloudreve", "OpenListTeam_OpenList", "komari-monitor_komari",
            "nxtrace_NTrace-core", "juggleim_im-server", "lejianwen_rustdesk-api", "fruitbars_simple-one-api",
            "bakito_adguardhome-sync"]
CALLS = re.compile(r'\.(HEAD|OPTIONS)\(\s*"|\.Handle\(\s*"([A-Za-z]+)"\s*,\s*"')
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
METHOD_WORD = re.compile(r"/?[A-Z]+")


def calls(root: Path):
    """(file, line, method) for each call in a file that imports Gin."""
    for path in sorted(root.rglob("*.go")):
        if "vendor" in path.parts or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "github.com/gin-gonic/gin" not in text:
            continue
        text = BLOCK_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)  # keeps the line numbers
        for match in CALLS.finditer(text):
            if "//" in text[text.rfind("\n", 0, match.start()) + 1 : match.start()]:
                continue
            yield path.relative_to(root).as_posix(), text.count("\n", 0, match.start()) + 1, (match.group(1) or match.group(2)).upper()


verbose = "-v" in args
PROJECTS = [name for name in PROJECTS if name in args] or PROJECTS
print(f"{'project':26s} {'routes':>6s} {'calls':>5s} {'listed':>6s} {'as method':>9s}")
for name in PROJECTS:
    root = ROOT / name
    if not root.exists():
        print(f"{name:26s} (missing)")
        continue
    endpoints = map_api_endpoints(root)["endpoints"]
    at = {(e["file"], e["line"], e["method"]) for e in endpoints}
    as_method = sum(1 for e in endpoints if METHOD_WORD.fullmatch(e["path"] or ""))
    found = listed = 0
    for rel, line, method in calls(root):
        found += 1
        if (rel, line, method) in at:
            listed += 1
        elif verbose:
            print(f"    not listed {rel}:{line} {method}")
    print(f"{name:26s} {len(endpoints):6d} {found:5d} {listed:6d} {as_method:9d}")
