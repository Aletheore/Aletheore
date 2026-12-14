"""Guards the `collected` list the tests-for ground truth writes.

A pytest id can itself contain "::" (an IPv6 address in a parametrized test), and a warning block that lists such a
test is not a file path: treating every line with "::" in it as `path::test` wrote function ids into `collected`,
which made the benchmark's suite denominator wrong for marshmallow.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "tests-for" / "truth_python.py"


def _module():
    spec = importlib.util.spec_from_file_location("truth_python", BENCH)
    assert spec is not None and spec.loader is not None, BENCH
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _completed(stdout: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def test_collected_files_keeps_file_paths_and_drops_ids(monkeypatch, tmp_path):
    module = _module()
    monkeypatch.setattr(
        module,
        "_run",
        lambda *args, **kwargs: _completed(
            "\n".join(
                [
                    "tests/test_decorators.py::test_decorated_processors[True]",
                    "tests/test_url.py::test_url_absolute_valid[http://[2001:db8::1]]",
                    "        <Function test_invalid_ip_deserialization[ff",  # the warning block that used to be a "file"
                ]
            )
        ),
    )
    assert module.collected_files(tmp_path, "tests", []) == ["tests/test_decorators.py", "tests/test_url.py"]


def test_collected_files_asks_pytest_for_one_node_id_per_line(monkeypatch, tmp_path):
    # A single -q prints a tree in the pytest versions this benchmark sees; -qq is what prints `path::test` lines.
    module = _module()
    seen: dict = {}

    def fake_run(cmd, cwd, check=True, env=None):
        seen["cmd"] = cmd
        return _completed("")

    monkeypatch.setattr(module, "_run", fake_run)
    module.collected_files(tmp_path, "tests", [])
    assert "-qq" in seen["cmd"] and "--collect-only" in seen["cmd"]
