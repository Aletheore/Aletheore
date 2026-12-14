"""Gate 1 for the usages rebuild: print a digest of the stored call graph the CURRENT source tree builds for a repo.

Run it once per source tree (PYTHONPATH=<tree>/src) and compare the digests; they must be identical, because the
usages work does not touch edge extraction. Also writes the section to --out so the precision benchmark can reuse it.

    PYTHONPATH=<tree>/src python gate_frozen_edges.py <repo> --out <file.json>
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("ALETHEORE_NO_EXACT_EDGES", "1")  # never score exact edges against SCIP truth (circular)

import aletheore  # noqa: E402
from aletheore.call_edges.store import map_call_graph  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("repo")
ap.add_argument("--out")
a = ap.parse_args()
section = map_call_graph(Path(a.repo))
payload = json.dumps({"files": section["files"], "edges": section["edges"]}, sort_keys=True)
print(f"source={Path(aletheore.__file__).parent} edges={len(section['edges'])} sha256={hashlib.sha256(payload.encode()).hexdigest()}")
if a.out:
    Path(a.out).write_text(json.dumps(section))
