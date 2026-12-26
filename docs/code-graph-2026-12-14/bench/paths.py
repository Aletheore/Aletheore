"""Where the benchmark reads and writes. Nothing here is tied to one machine: set the variables to rerun elsewhere.

BENCH_SCRATCH  a working directory holding `cg/<repo>` (the scanned repositories), `venv` (a virtualenv with
               Aletheore installed) and the run logs; default `./bench-scratch`
BENCH_SRC      the `src` directory of the Aletheore checkout under test; default: the checkout this file is in
"""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = os.environ.get("BENCH_SCRATCH", str(Path.cwd() / "bench-scratch"))
B = os.environ.get("BENCH_DIR", str(HERE))
SRC = os.environ.get("BENCH_SRC", str(HERE.parents[2] / "src"))
PY = os.environ.get("BENCH_PY", f"{S}/venv/bin/python")
# the one tasks file: make_tasks writes it, run_agent, score and systems read it
TASKS = Path(B) / "tasks.json"
