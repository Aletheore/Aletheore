"""An independent check of the ThinkPHP reader on tigshop/Tigshop (pinned in rules-evidence-pins.txt): the URLs its admin client calls.

The client (view/Tigshop-Admin/src/api/**/*.ts) sends every request to VITE_REQUEST_URL_PREFIX (`/adminapi`) + `url`, so each
`request({ url: "product/brand/list", method: "get" })` names a route the backend is expected to answer. The script counts the calls
a route found by the scanner answers and sorts the others by what the code shows: a URL the client builds at run time, a path the
backend lists under another method, a path no listed route has. The backend is the PHP one of two, and the client is shared, so a
call without a route is not by itself a miss of the reader: `rules_evidence.py thinkphp` counts the declarations.

    python thinkphp_client_calls.py
"""
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from aletheore.endpoints import map_api_endpoints

ROOT = Path.home() / "dev/rules-evidence/tigshop_Tigshop"
routes = [(e["method"], e["path"]) for e in map_api_endpoints(ROOT / "php")["endpoints"] if e["framework"] == "thinkphp"]
patterns = [(method, re.compile(re.sub(r"\\\{\w+\??\\\}", "[^/]+", re.escape(path)) + "$")) for method, path in routes]
calls = set()
for file in (ROOT / "view/Tigshop-Admin/src/api").rglob("*.ts"):
    lines = file.read_text(encoding="utf-8", errors="ignore").splitlines()
    for number, line in enumerate(lines):
        if not re.search(r"\burl:", line):
            continue
        method = next((m.group(1).upper() for near in lines[number:number + 4] if (m := re.search(r"method:\s*[\"'`](\w+)[\"'`]", near))), None)
        for _quote, url in re.findall(r"([\"'`])([^\"'`]*)\1", line.split("url:", 1)[1]):  # both arms of `shop ? "a/b" : "c/d"`
            if "/" in url:
                calls.add((method, "/adminapi/" + url.split("?")[0].lstrip("/")))
outcome = Counter()
for method, url in calls:
    answering = {verb for verb, pattern in patterns if pattern.match(url)}
    if url.endswith("/") or "${" in url:
        outcome["built at run time (the literal is only a part of the URL)"] += 1
    elif method is None:  # none in this client: every `url:` is followed by its `method:`
        outcome["states no method in the three lines after its URL"] += 1
    elif method in answering or "ANY" in answering:
        outcome["answered by a listed route"] += 1
    elif answering:
        outcome["listed under another method"] += 1
    else:
        outcome["no listed route has the path"] += 1
print(f"{len(routes)} ThinkPHP routes; {len(calls)} distinct calls in the admin client")
for reason, count in outcome.most_common():
    print(f"  {count:4d} {reason}")
