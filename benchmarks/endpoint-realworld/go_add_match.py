"""Echo and Fiber routes registered with `Add` or `Match`, the method given as an argument, and what the scanner lists for them
(see RESULTS.md, "Echo and Fiber routes given a method argument").

A grep finds, without the scanner, the calls in the files that import Echo or Fiber: `Add("GET", "/p", ..)`,
`Add(http.MethodGet, "/p", ..)`, `Add(fiber.MethodGet, "/p", ..)`, `Match([]string{..}, "/p", ..)` and Fiber v3's
`Add([]string{..}, "/p", ..)`, outside comments, with each method in capitals (`q.Add("page", "2")` is a query value). The methods
each call should give are read from its text, and each (call, method) is looked up in the scanner's output by file, line and method.
The projects are pinned in rules-evidence-pins.txt and cloned into ~/dev/rules-evidence/<name>.

    python go_add_match.py                 # every project
    python go_add_match.py versity_versitygw
    python go_add_match.py -v              # and each method that is not listed
    python go_add_match.py --src DIR       # with the scanner of another checkout's src/, for the "before" numbers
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
# immich-kiosk and versitygw were read while writing the fix; the other eight were scored once before any of their code was read
PROJECTS = ["damongolding_immich-kiosk", "versity_versitygw", "NdoleStudio_httpsms", "GMWalletApp_epusdt", "studygolang_studygolang",
            "mr-karan_logchef", "mynaparrot_plugNmeet-server", "open-uem_openuem-console", "containerish_OpenRegistry",
            "ovumcy_ovumcy-web"]
METHOD = r'"[A-Z]+"|(?:http|fiber)\.Method[A-Z][a-z]+|echo\.[A-Z]+'  # a method written in capitals, as Echo and Fiber need
CALLS = re.compile(rf'\.(?:Add|Match)\(\s*((?:{METHOD})|\[\]string\s*\{{[^}}]*\}})\s*,\s*"')
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
LINE_COMMENT = re.compile(r"//[^\n]*")


def methods(argument: str) -> list[str]:
    return [m.strip('"').upper() if m.startswith('"') else m.split(".")[1].removeprefix("Method").upper()
            for m in re.findall(METHOD, argument)]


def calls(root: Path):
    """(file, line, methods) for each call in a file that imports Echo or Fiber."""
    for path in sorted(root.rglob("*.go")):
        if "vendor" in path.parts or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "github.com/labstack/echo" not in text and "github.com/gofiber/fiber" not in text:
            continue
        text = BLOCK_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)  # keeps the line numbers
        text = LINE_COMMENT.sub("", text)
        for match in CALLS.finditer(text):
            yield path.relative_to(root).as_posix(), text.count("\n", 0, match.start()) + 1, methods(match.group(1))


verbose = "-v" in args
PROJECTS = [name for name in PROJECTS if name in args] or PROJECTS
print(f"{'project':28s} {'routes':>6s} {'calls':>5s} {'methods':>7s} {'listed':>6s}")
for name in PROJECTS:
    root = ROOT / name
    if not root.exists():
        print(f"{name:28s} (missing)")
        continue
    endpoints = map_api_endpoints(root)["endpoints"]
    at = {(e["file"], e["line"], e["method"]) for e in endpoints}
    found = expected = listed = 0
    for rel, line, wanted in calls(root):
        found += 1
        for method in wanted:
            expected += 1
            if (rel, line, method) in at:
                listed += 1
            elif verbose:
                print(f"    not listed {rel}:{line} {method}")
    print(f"{name:28s} {len(endpoints):6d} {found:5d} {expected:7d} {listed:6d}")
