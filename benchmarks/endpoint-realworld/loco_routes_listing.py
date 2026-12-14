"""Scores the Loco reader against the route listing of `cargo loco routes` (see RESULTS.md, "Loco").

Loco builds its router at run time, so the framework itself can print every route it serves. The scanner reads the Rust source; this script
reads the listing the built application prints, so the two share nothing but the project. A route counts as matched when both give its
method and its full path. The three routes Loco registers on its own (`/_health`, `/_ping`, `/_readiness`) are in no source file of the
project, so they are left out of the comparison and counted apart.

Produce a listing (the project is built, which takes a few minutes the first time; `-e development` needs a config/development.yaml):

    cd <project> && cargo run -q -- routes -e development > ~/dev/rules-evidence/loco-listings/<name>.txt

    python loco_routes_listing.py                  # every project that has a listing
    python loco_routes_listing.py <name> -v        # one, with the routes only one side has
"""
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.endpoints import map_api_endpoints

ROOT = Path.home() / "dev/rules-evidence"
LISTINGS = ROOT / "loco-listings"
METHODS = r"((?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS|TRACE)(?:,(?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS|TRACE))*)"  # `GET,POST`: one path, two verbs
LINE = re.compile(rf"\b{METHODS}\s+(/\S*)\s*$")
ROOT_LINE = re.compile(rf"^/\s+{METHODS}\s*$")  # the route at "/" prints no path column
BUILT_IN = {"/_health", "/_ping", "/_readiness"}


def listed_routes(text: str) -> tuple[Counter, int]:
    """(method, path) of every route of a `cargo loco routes` listing (the last column of each line is the full path), and the built-in ones."""
    routes, built_in = Counter(), 0
    for line in re.sub(r"\x1b\[[0-9;]*m", "", text).splitlines():
        if root := ROOT_LINE.match(line):
            routes.update((method, "/") for method in root.group(1).split(","))
            continue
        found = LINE.search(line)
        if found is None:
            continue
        if found.group(2) in BUILT_IN:
            built_in += 1
        else:
            routes.update((method, found.group(2)) for method in found.group(1).split(","))
    return routes, built_in


def score(name: str, verbose: bool) -> None:
    spec, built_in = listed_routes((LISTINGS / f"{name}.txt").read_text(encoding="utf-8", errors="ignore"))
    listed = [e for e in map_api_endpoints(ROOT / name)["endpoints"] if e["framework"] == "loco"]
    read = Counter((e["method"], e["path"]) for e in listed if not e["unresolved"])
    print(f"{name:40} cargo loco routes {sum(spec.values()):4}  listed {len(listed):4}  matched {sum((spec & read).values()):4}  "
          f"only in listing {sum((spec - read).values()):4}  only in source {sum((read - spec).values()):4}  "
          f"unresolved {sum(1 for e in listed if e['unresolved']):3}  built-in {built_in}")
    if verbose:
        for label, routes in (("only in listing", spec - read), ("only in source", read - spec)):
            for (method, path), count in sorted(routes.items(), key=lambda item: (item[0][1], item[0][0])):
                print(f"    {label}: {method} {path}" + (f" x{count}" if count > 1 else ""))


if __name__ == "__main__":
    names = [arg for arg in sys.argv[1:] if not arg.startswith("-")] or sorted(p.stem for p in LISTINGS.glob("*.txt"))
    for project_name in names:
        score(project_name, "-v" in sys.argv)
