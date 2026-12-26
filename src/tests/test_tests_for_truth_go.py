"""benchmarks/tests-for/truth_go.py: a Go test name repeated in package x and x_test credits both files."""

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "benchmarks" / "tests-for" / "truth_go.py"

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="go toolchain not installed")


def _load():
    spec = importlib.util.spec_from_file_location("truth_go", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fixture(root: Path) -> Path:
    pkg = root / "x"
    pkg.mkdir(parents=True)
    (root / "go.mod").write_text("module example.com/m\n\ngo 1.21\n")
    (pkg / "x.go").write_text("package x\n\nfunc Add(a, b int) int { return a + b }\n")
    (pkg / "x_test.go").write_text(
        'package x\n\nimport "testing"\n\nfunc TestX(t *testing.T) {\n\tif Add(1, 2) != 3 {\n\t\tt.Fatal("add")\n\t}\n}\n')
    (pkg / "x_ext_test.go").write_text(
        'package x_test\n\nimport (\n\t"testing"\n\n\t"example.com/m/x"\n)\n\n'
        'func TestX(t *testing.T) {\n\tif x.Add(2, 2) != 4 {\n\t\tt.Fatal("add")\n\t}\n}\n')
    return root


def test_repeated_test_name_maps_to_every_defining_file(tmp_path):
    repo = _fixture(tmp_path / "m")
    found = _load().test_files_and_funcs(repo, "x")
    assert {name: sorted(files) for name, files in found.items()} == {"TestX": ["x/x_ext_test.go", "x/x_test.go"]}


def test_repeated_test_name_credits_both_files_and_runs_once(tmp_path, monkeypatch):
    repo = _fixture(tmp_path / "m")
    out = tmp_path / "truth.json"
    module = _load()
    monkeypatch.setattr("sys.argv", ["truth_go.py", str(repo), str(out)])
    module.main()
    doc = json.loads(out.read_text())
    assert doc["truth"]["x/x.go"] == ["x/x_ext_test.go", "x/x_test.go"]
    assert doc["collected"] == ["x/x_ext_test.go", "x/x_test.go"]
    assert doc["tests_run"] == 1
