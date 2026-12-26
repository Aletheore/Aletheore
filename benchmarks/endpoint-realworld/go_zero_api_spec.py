"""Scores the go-zero reader against the `.api` files of real projects (see RESULTS.md, "go-zero").

A go-zero service is described in a `.api` file, and goctl writes `routes.go` from it. The scanner reads the Go code; this script
reads the `.api` files with a parser of its own, so the two share nothing but the project. A route counts as matched when both
give its method and its path, the `prefix` of its `@server` block included.

    python go_zero_api_spec.py                    # every go-zero project pinned in rules-evidence-pins.txt
    python go_zero_api_spec.py zeromicro_zero-examples -v   # one, with the routes only one side has
"""
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.endpoints import map_api_endpoints

ROOT = Path.home() / "dev/rules-evidence"
PROJECTS = ["zeromicro_zero-examples", "nivin-studio_go-zero-mall", "Mikaelemmmm_go-zero-looklook", "suyuan32_simple-admin-core",
            "feihua_zero-admin", "jackluo2012_datacenter", "zhoushuguang_lebron", "zhoushuguang_beyond", "unitedrhino_things",
            "cherish-chat_xxim-server"]
ROUTE = re.compile(r"^\s*(get|post|put|delete|patch|head|options)\s+(/[^\s(]*)", re.IGNORECASE)


def api_routes(text: str) -> list[tuple[str, str]]:
    """(method, path) of every route line in a `.api` file, under the `prefix` of the `@server` block before its service."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    routes, prefix, pending, in_server, in_service = [], "", "", False, False
    for line in text.splitlines():
        line = re.sub(r"//.*", "", line)
        if in_server:  # `@server (` .. `)`: the options of the next service block
            found = re.search(r"\bprefix\s*:\s*\"?([^\s\")]+)", line)
            pending = found.group(1) if found else pending
            in_server = ")" not in line
        elif re.match(r"\s*@server\b", line) and not in_service:
            found = re.search(r"\bprefix\s*:\s*\"?([^\s\")]+)", line)
            pending = found.group(1) if found else ""
            in_server = ")" not in line
        elif re.match(r"\s*service\s+[\w-]+\s*\{?", line) and not in_service:
            in_service, prefix, pending = True, pending, ""
        elif in_service and line.strip() == "}":
            in_service = False
        elif in_service and (found := ROUTE.match(line)):
            path = found.group(2)
            if prefix:  # goctl writes `rest.WithPrefix(path.Join("/", prefix))`, and go-zero joins that with the path
                path = "/" + "/".join(part for part in f"{prefix}/{path}".split("/") if part)
            routes.append((found.group(1).upper(), path))
    return routes


def score(name: str, verbose: bool) -> None:
    project = ROOT / name
    spec = Counter()
    for file in sorted(project.rglob("*.api")):
        spec.update(api_routes(file.read_text(encoding="utf-8", errors="ignore")))
    listed = [e for e in map_api_endpoints(project)["endpoints"] if e["framework"] == "go_zero"]
    read = Counter((e["method"], e["path"]) for e in listed if not e["unresolved"])
    matched = sum((spec & read).values())
    print(f"{name:45} .api {sum(spec.values()):4}  listed {len(listed):4}  matched {matched:4}  "
          f"only in .api {sum((spec - read).values()):4}  only in Go {sum((read - spec).values()):4}  "
          f"unresolved {sum(1 for e in listed if e['unresolved']):3}")
    if verbose:
        for label, routes in (("only in .api", spec - read), ("only in Go", read - spec)):
            for (method, path), count in sorted(routes.items(), key=lambda item: (item[0][1], str(item[0][0]))):
                print(f"    {label}: {method} {path}" + (f" x{count}" if count > 1 else ""))


if __name__ == "__main__":
    names = [arg for arg in sys.argv[1:] if not arg.startswith("-")] or PROJECTS
    for project_name in names:
        score(project_name, "-v" in sys.argv)
