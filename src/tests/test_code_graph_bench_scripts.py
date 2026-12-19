"""The code graph benchmark scripts share one tasks file: the one make_tasks writes is the one the others read."""
import importlib.util
from pathlib import Path

BENCH = Path(__file__).resolve().parents[2] / "docs" / "code-graph-2026-12-14" / "bench"


def test_every_script_reads_and_writes_the_tasks_file_through_paths():
    spec = importlib.util.spec_from_file_location("bench_paths", BENCH / "paths.py")
    paths = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(paths)
    assert paths.TASKS == Path(paths.B) / "tasks.json"
    for name in ("make_tasks.py", "run_agent.py", "score.py", "systems.py"):
        text = (BENCH / name).read_text()
        assert "TASKS" in text and "tasks.json" not in text, name


def test_no_script_hardcodes_a_machine_path():
    for script in BENCH.glob("*.py"):
        text = script.read_text()
        assert "/private/tmp" not in text and "/Users/" not in text, script.name
