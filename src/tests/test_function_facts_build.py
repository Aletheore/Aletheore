from pathlib import Path

from typer.testing import CliRunner

from aletheore.cli import app
from aletheore.function_facts import store
from aletheore.function_facts.build import extract_repo


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("def a():\n    return b()\n\ndef b():\n    return 1\n")
    (tmp_path / "pkg" / "w.ts").write_text("export function w() { return 1; }\n")
    (tmp_path / "min.js").write_text("var a=1;" * 5000)  # one 40 KB line: minified
    (tmp_path / "notes.md").write_text("# x\n")
    return tmp_path


def test_extract_repo_covers_languages_and_skips_minified(tmp_path: Path):
    files = extract_repo(_repo(tmp_path))
    assert [(f.file, f.skipped) for f in files] == [("min.js", "minified"), ("pkg/a.py", ""), ("pkg/w.ts", "")]
    assert [fn.qualified_name for fn in files[1].functions] == ["a", "b"]


def test_extract_repo_only_filters(tmp_path: Path):
    files = extract_repo(_repo(tmp_path), only={"pkg/w.ts"})
    assert [f.file for f in files] == ["pkg/w.ts"]


def test_facts_command_reads_the_index(tmp_path: Path):
    repo = _repo(tmp_path)
    runner = CliRunner()
    empty = runner.invoke(app, ["facts", "pkg/a.py", str(repo)])
    assert "not indexed yet" in empty.output
    store.save(repo, extract_repo(repo))
    out = runner.invoke(app, ["facts", "pkg/a.py", str(repo)])
    assert out.exit_code == 0 and "a  (pkg/a.py:1-2)" in out.output and "L2 b()" in out.output
    sym = runner.invoke(app, ["facts", "b", str(repo), "--json"])
    assert '"qualified_name": "b"' in sym.output
