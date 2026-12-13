"""Go routes whose method is an argument written as a net/http constant, and what the scanner lists for them (see RESULTS.md,
"Go methods given as net/http constants").

A grep finds, without the scanner, the calls that give the method that way: gorilla/mux `.Methods(http.MethodGet)`, chi
`Method(http.MethodPut, ..)` and `MethodFunc(..)`, httprouter `Handle(http.MethodPut, ..)`, `Handler(..)` and `HandlerFunc(..)`. Each call
is then looked up in the scanner's output by file and line. The projects are pinned in rules-evidence-pins.txt and cloned into
~/dev/rules-evidence/<name>.

    python go_method_arguments.py                 # every project
    python go_method_arguments.py vouch_vouch-proxy
    python go_method_arguments.py -v              # and each call that is not listed
    python go_method_arguments.py --src DIR       # with the scanner of another checkout's src/, for the "before" numbers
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
# go-httpbin and s3manager were read while writing the fix; the other eight were scored once before any of their code was read
PROJECTS = ["ahmetb_go-httpbin", "cloudlena_s3manager", "qri-io_qri", "CrunchyData_pg_tileserv", "periskop-dev_periskop",
            "smallstep_certificates", "beeper_babbleserv", "vouch_vouch-proxy", "RealImage_QLedger", "alibaba_open-local"]
CALLS = re.compile(r"\.Methods\([^()]*\bhttp\.Method[A-Z]|\.(?:Method|MethodFunc|Handle|Handler|HandlerFunc)\(\s*http\.Method[A-Z]")


def statement_start(text: str, pos: int) -> int:
    """Where the statement holding `pos` starts: back over the calls it is chained on, their arguments included."""
    depth, i = 0, pos - 1
    while i >= 0:
        char = text[i]
        if char in ")]}":
            depth += 1
        elif char in "([{":
            if depth == 0:
                break
            depth -= 1
        elif char == "\n" and depth == 0:
            above = text[text.rfind("\n", 0, i) + 1 : i].strip()
            if not above.endswith(".") or above.startswith("//"):  # a chain continues from a line that ends with a dot
                break
        i -= 1
    return i + 1


def calls(root: Path):
    """(file, line of the statement the call belongs to, the matched text) for each call that names a net/http method constant."""
    for path in sorted(root.rglob("*.go")):
        if "vendor" in path.parts or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in CALLS.finditer(text):
            if "//" in text[text.rfind("\n", 0, match.start()) + 1 : match.start()]:
                continue
            start = statement_start(text, match.start())
            start += len(text[start:]) - len(text[start:].lstrip())
            yield path.relative_to(root).as_posix(), text.count("\n", 0, start) + 1, match.group(0)


verbose = "-v" in args
PROJECTS = [name for name in PROJECTS if name in args] or PROJECTS
print(f"{'project':26s} {'routes':>6s} {'calls':>5s} {'listed':>6s}")
for name in PROJECTS:
    root = ROOT / name
    if not root.exists():
        print(f"{name:26s} (missing)")
        continue
    endpoints = map_api_endpoints(root)["endpoints"]
    at = {(e["file"], e["line"]) for e in endpoints if e["method"]}
    found = listed = 0
    for rel, line, text in calls(root):
        found += 1
        if (rel, line) in at:
            listed += 1
        elif verbose:
            print(f"    not listed {rel}:{line} {text}")
    print(f"{name:26s} {len(endpoints):6d} {found:5d} {listed:6d}")
