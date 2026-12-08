"""Store the scanner's endpoint list for each sample app: data/<app>/endpoints.json.

Needs the aletheore environment (tree-sitter). The list is committed so score.py
runs anywhere; rerun this after the scanner changes.
"""
import json
import sys
from pathlib import Path

from aletheore.endpoints import map_api_endpoints

HERE = Path(__file__).parent
for app_dir in sorted((HERE / "apps").iterdir()):
    if not (app_dir / "app.json").exists():
        continue
    result = map_api_endpoints(app_dir, ignored_paths=["node_modules", "target", "bin", "obj", "vendor"])
    out = HERE / "data" / app_dir.name / "endpoints.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result["endpoints"], indent=1) + "\n")
    print(app_dir.name, len(result["endpoints"]), "endpoints", file=sys.stderr)
