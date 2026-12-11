"""Store the scanner's endpoint list for each sample app: data/<app>/endpoints.json.

Needs the aletheore environment (tree-sitter). The list is committed so score.py
runs anywhere; rerun this after the scanner changes.
"""
import json
import sys
from pathlib import Path

from aletheore.endpoints import map_api_endpoints

HERE = Path(__file__).parent
for entry in sorted((HERE / "apps").iterdir()):
    if not (entry / "app.json").exists():
        continue
    cfg = json.loads((entry / "app.json").read_text())
    source = HERE / "apps" / cfg["base"] if "base" in cfg else entry  # a variant shares its base app's source
    result = map_api_endpoints(source, ignored_paths=["node_modules", "target", "bin", "obj", "vendor"])
    out = HERE / "data" / entry.name / "endpoints.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result["endpoints"], indent=1) + "\n")
    print(entry.name, len(result["endpoints"]), "endpoints", file=sys.stderr)
