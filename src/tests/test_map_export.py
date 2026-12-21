import json
import re

from aletheore.map_export import export_html, format_hash, parse_hash
from tests.test_dashboard import make_repo_with_evidence


def exported(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    out = export_html(repo, tmp_path / "map.html")
    return repo, out, out.read_text(encoding="utf-8")


def snapshot_of(html):
    return json.loads(re.search(r"window\.__SNAPSHOT__ = (\{.*?\});</script>", html, re.S).group(1))


def test_export_is_single_file_without_external_urls(tmp_path):
    _repo, _out, html = exported(tmp_path)
    assert "<link" not in html and "<script src" not in html
    assert not re.search(r'(src|href)\s*=\s*["\']https?://', html)
    assert "/static/" not in html


def test_export_contains_map_nodes(tmp_path):
    _repo, _out, html = exported(tmp_path)
    snap = snapshot_of(html)
    assert snap["/api/map?lens=risk"]["nodes"]
    assert any(k.startswith("/api/node?id=") for k in snap)
    assert all(l in "".join(snap) for l in ("lens=hot", "lens=dead", "lens=endpoints"))


def test_export_embeds_no_files_outside_scan(tmp_path):
    repo, _out, html = exported(tmp_path)
    (repo / "secret.txt").write_text("TOP-SECRET-NOT-SCANNED")
    out = export_html(repo, tmp_path / "again.html")
    assert "TOP-SECRET-NOT-SCANNED" not in out.read_text(encoding="utf-8")
    scanned = {m["path"] for m in json.loads((repo / ".aletheore/air.json").read_text())["repository"]["modules"]}
    for key in snapshot_of(html):
        if key.startswith("/api/source?path="):
            from urllib.parse import unquote
            assert unquote(key.split("=", 1)[1]) in scanned


def test_export_never_names_an_underlying_scanner(tmp_path):
    _repo, _out, html = exported(tmp_path)
    low = html.lower()
    assert not any(w in low for w in ("bearer", "semgrep", "trivy", "gosec", "bandit"))


def test_hash_roundtrip():
    state = {"n": "src/aletheore", "f": "src/aletheore/cli.py", "fn": "main", "lens": "hot", "dir": "depends_on"}
    assert parse_hash(format_hash(state)) == state
    assert parse_hash("#n=a%2Fb&lens=risk") == {"n": "a/b", "lens": "risk"}
    assert parse_hash("") == {} and parse_hash("#junk&=&lens=bogus") == {}
    assert format_hash({"lens": "risk"}) == "#lens=risk"


def test_cli_export_writes_one_file(tmp_path):
    from typer.testing import CliRunner

    from aletheore.cli import app

    repo = make_repo_with_evidence(tmp_path)
    out = tmp_path / "out.html"
    result = CliRunner().invoke(app, ["dashboard", str(repo), "--export", str(out)])
    assert result.exit_code == 0, result.output
    assert out.exists() and "__SNAPSHOT__" in out.read_text(encoding="utf-8")


def test_cli_export_without_a_scan_fails_clearly(tmp_path):
    from typer.testing import CliRunner

    from aletheore.cli import app

    empty = tmp_path / "empty"
    empty.mkdir()
    result = CliRunner().invoke(app, ["dashboard", str(empty), "--export", str(tmp_path / "x.html")])
    assert result.exit_code == 1 and "scan" in result.output.lower()


def test_no_source_export_embeds_no_code_and_says_so(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    for m in json.loads((repo / ".aletheore/air.json").read_text())["repository"]["modules"]:
        (repo / m["path"]).parent.mkdir(parents=True, exist_ok=True)
        (repo / m["path"]).write_text("print('hello')\n")
    full = export_html(repo, tmp_path / "full.html")
    lean = export_html(repo, tmp_path / "lean.html", include_source=False)
    assert any(k.startswith("/api/source?") for k in snapshot_of(full.read_text(encoding="utf-8")))
    snap = snapshot_of(lean.read_text(encoding="utf-8"))
    assert not any(k.startswith("/api/source?") for k in snap)
    assert snap["/api/map?lens=risk"]["nodes"]  # the map itself is still there
    assert "no-source" in lean.read_text(encoding="utf-8")


def test_cli_no_source_flag(tmp_path):
    from typer.testing import CliRunner

    from aletheore.cli import app

    repo = make_repo_with_evidence(tmp_path)
    out = tmp_path / "lean.html"
    result = CliRunner().invoke(app, ["dashboard", str(repo), "--export", str(out), "--no-source"])
    assert result.exit_code == 0, result.output
    assert not any(k.startswith("/api/source?") for k in snapshot_of(out.read_text(encoding="utf-8")))


def test_export_carries_no_contributor_email_or_tool_name_in_skip_reasons(tmp_path):
    repo = make_repo_with_evidence(tmp_path)
    air = repo / ".aletheore" / "air.json"
    evidence = json.loads(air.read_text())
    evidence.setdefault("git", {})["ownership"] = [
        {"email": "dev@example.org", "names": ["Dev One"], "commit_count": 3, "percent": 1.0},
    ]
    evidence["git"].setdefault("available", True)
    evidence["git"].setdefault("total_commits", 3)
    analysis = evidence["security"]["static_analysis"]
    analysis["tools_skipped"] = [{"tool": "semgrep", "reason": "semgrep disabled (ALETHEORE_DISABLE_SEMGREP is set)"}]
    air.write_text(json.dumps(evidence))
    html = export_html(repo, tmp_path / "shared.html").read_text(encoding="utf-8")
    assert "dev@example.org" not in html
    assert "semgrep" not in html.lower()
    owners = snapshot_of(html)["/api/evidence"]["git_activity"]["ownership"]
    assert owners == [{"names": ["Dev One"], "commit_count": 3, "percent": 1.0}]
