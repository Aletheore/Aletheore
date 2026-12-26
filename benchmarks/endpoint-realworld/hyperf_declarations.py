"""Hyperf route declarations, line by line, against what the scanner lists (projects pinned in rules-evidence-pins.txt).

A declaration is a line a regex of its own finds: a `Router::addRoute(` / `Router::get(` .. call, or a `GetMapping` / `RequestMapping` ..
annotation, as a PHP 8 attribute (`#[GetMapping(`) or in a docblock (`@GetMapping(`). For each project the script counts the declarations
on whose line the scanner lists a Hyperf route and prints the ones it does not. It also counts the lines the scanner lists that the regex
does not find: an `AutoController` method has no annotation of its own, so its routes land there. The regex knows nothing of prefixes or
methods, so this checks that no declaration is skipped, not that a path is right.

    python hyperf_declarations.py                      # every project
    python hyperf_declarations.py mochat-cloud_mochat  # some
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.endpoints import map_api_endpoints

R = Path.home() / "dev/rules-evidence"
# the first three were read while writing the reader; the other nine were scored once before any of their code was read
PROJECTS = ["AuroraYolo_hyperf-chat", "jxy918_hyperf-ddz", "hyperf-cms_hyperf-api", "mochat-cloud_mochat", "bufanyun_hyperf-iot",
            "penghcheng_hyperf-admin", "Double-Jin_jin-microservices", "kvnZero_hyperf-APIJSON", "zhlhuang_hcms", "AdmUU_Admin.IM",
            "hyperf-admin_hyperf-admin", "mineadmin_MineAdmin"]
DECLARATION = re.compile(r"\bRouter::(?:addRoute|get|post|put|delete|patch|head)\s*\(|(?:#\[|@)(?:Request|Get|Post|Put|Patch|Delete)Mapping\b")

for name in sys.argv[1:] or PROJECTS:
    root = R / name
    if not root.exists():
        print(f"{name}: missing")
        continue
    declared = set()
    for file in root.rglob("*.php"):
        if "vendor" in file.relative_to(root).parts:
            continue
        for number, line in enumerate(file.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if DECLARATION.search(line):
                declared.add((file.relative_to(root).as_posix(), number))
    routes = [e for e in map_api_endpoints(root)["endpoints"] if e["framework"] == "hyperf"]
    listed = {(e["file"], e["line"]) for e in routes}
    print(f"{name}: {len(routes)} routes, {sum(e['unresolved'] for e in routes)} unresolved; {len(declared)} declarations, "
          f"{len(declared & listed)} listed, {len(declared - listed)} not; {len(listed - declared)} listed lines the regex does not find")
    for file, number in sorted(declared - listed):
        print(f"    not listed: {file}:{number}")
