import json
import os
from unittest.mock import MagicMock, patch

from aletheore.static_analysis.joern_scanner import check_joern


def _mock_run(returncode: int = 0, stdout: str = "", stderr: str = "") -> MagicMock:
    result = MagicMock()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    return result


def test_check_joern_is_checked_true_with_no_findings_when_no_go_source(tmp_path):
    with patch("aletheore.static_analysis.joern_scanner.shutil.which") as mock_which:
        result = check_joern(tmp_path)

    mock_which.assert_not_called()
    assert result == {"checked": True, "reason": None, "findings": [], "not_applicable": "no Go source files"}


def test_check_joern_reports_not_installed(tmp_path):
    (tmp_path / "main.go").write_text("package main\n")

    with patch("aletheore.static_analysis.joern_scanner.shutil.which", return_value=None):
        result = check_joern(tmp_path)

    assert result == {"checked": False, "reason": "joern not installed", "findings": []}


def test_check_joern_requires_a_go_mod(tmp_path):
    # Real requirement confirmed live: gosrc2cpg needs a go.mod at (or
    # above) the parse target to resolve module context - a bare
    # subdirectory of a larger module fails immediately without one.
    (tmp_path / "main.go").write_text("package main\n")

    with patch("aletheore.static_analysis.joern_scanner.shutil.which", return_value="/usr/local/bin/joern"):
        result = check_joern(tmp_path)

    assert result["checked"] is False
    assert "go.mod" in result["reason"]


def test_check_joern_parses_real_finding_shape(tmp_path):
    (tmp_path / "go.mod").write_text("module example\n\ngo 1.21\n")
    (tmp_path / "main.go").write_text("package main\n")

    findings_payload = [
        {
            "tool": "joern",
            "rule_id": "asymmetric-cache-trust-go",
            "severity": "critical",
            "type": "vulnerability",
            "path": "service.go",
            "line": 117,
            "message": "asymmetric cache trust",
        }
    ]

    def fake_run(cmd, **kwargs):
        if "gosrc2cpg" in cmd[0]:
            cpg_path = cmd[cmd.index("-o") + 1]
            with open(cpg_path, "w") as f:
                f.write("fake cpg")
            return _mock_run(0)
        # joern --script ... --param outputPath=...
        output_path = None
        for arg in cmd:
            if arg.startswith("outputPath="):
                output_path = arg.split("=", 1)[1]
        with open(output_path, "w") as f:
            json.dump(findings_payload, f)
        return _mock_run(0)

    with patch("aletheore.static_analysis.joern_scanner.shutil.which", side_effect=lambda name: f"/usr/local/bin/{name}"), \
         patch("aletheore.static_analysis.joern_scanner.subprocess.run", side_effect=fake_run):
        result = check_joern(tmp_path)

    assert result["checked"] is True
    assert result["findings"] == findings_payload


def test_check_joern_resolves_which_to_absolute_paths(tmp_path):
    # Real gap found via audit: this scanner was missed by the sibling fix
    # (bandit/semgrep/gosec/pmd/bearer/sonarqube/trivy) for the same class
    # - shutil.which() can return a path relative to a relative PATH
    # entry, and both subprocess calls below switch cwd to a throwaway
    # tmp_path - a scanned (untrusted) repo could shadow a bare relative
    # name with its own same-named executable (Strix security review,
    # 2026-10-15).
    (tmp_path / "go.mod").write_text("module example\n\ngo 1.21\n")
    (tmp_path / "main.go").write_text("package main\n")

    called_cmds = []

    def fake_run(cmd, **kwargs):
        called_cmds.append(cmd)
        if "gosrc2cpg" in cmd[0]:
            cpg_path = cmd[cmd.index("-o") + 1]
            with open(cpg_path, "w") as f:
                f.write("fake cpg")
            return _mock_run(0)
        output_path = None
        for arg in cmd:
            if arg.startswith("outputPath="):
                output_path = arg.split("=", 1)[1]
        with open(output_path, "w") as f:
            json.dump([], f)
        return _mock_run(0)

    with patch(
        "aletheore.static_analysis.joern_scanner.shutil.which",
        side_effect=lambda name: f"relative/{name}",
    ), patch("aletheore.static_analysis.joern_scanner.subprocess.run", side_effect=fake_run):
        check_joern(tmp_path)

    assert len(called_cmds) == 3  # CPG build, injection query, data-flow query
    for cmd in called_cmds:
        assert os.path.isabs(cmd[0])
        assert not cmd[0].startswith("relative/")


def test_check_joern_drops_dash_prefixed_exclude_names_instead_of_passing_them_as_argv(tmp_path):
    # Real gap found via audit: unlike every sibling scanner (which join a
    # flag and its value into one argv token), this one appends `name` as
    # its own separate element after `--exclude` - a slash-free
    # .aletheore.json ignored_paths entry starting with `-` (fully
    # attacker-controlled when scanning a third-party repo) would reach
    # gosrc2cpg's own argument parser looking like a new flag rather than
    # --exclude's value.
    (tmp_path / "go.mod").write_text("module example\n\ngo 1.21\n")
    (tmp_path / "main.go").write_text("package main\n")

    build_cmd = []

    def fake_run(cmd, **kwargs):
        if "gosrc2cpg" in cmd[0]:
            build_cmd.extend(cmd)
            cpg_path = cmd[cmd.index("-o") + 1]
            with open(cpg_path, "w") as f:
                f.write("fake cpg")
            return _mock_run(0)
        output_path = None
        for arg in cmd:
            if arg.startswith("outputPath="):
                output_path = arg.split("=", 1)[1]
        with open(output_path, "w") as f:
            json.dump([], f)
        return _mock_run(0)

    with patch(
        "aletheore.static_analysis.joern_scanner.excluded_dir_names",
        return_value=["node_modules", "--output=/etc/passwd"],
    ), patch(
        "aletheore.static_analysis.joern_scanner.shutil.which",
        side_effect=lambda name: f"/usr/local/bin/{name}",
    ), patch("aletheore.static_analysis.joern_scanner.subprocess.run", side_effect=fake_run):
        check_joern(tmp_path)

    assert "--output=/etc/passwd" not in build_cmd
    assert "node_modules" in build_cmd
    assert build_cmd.count("--exclude") == 1  # only the safe entry survived


def test_check_joern_excludes_findings_under_worktrees_dir(tmp_path):
    # Real bug found via audit (2026-09-21): unlike bandit/bearer/gosec/
    # semgrep/sonarqube, check_joern never called filter_findings, so a
    # finding under .worktrees/ or .repowise/ (or a user's ignored_paths)
    # reached the caller unfiltered - exactly the class of duplicate/noise
    # finding filter_findings exists to strip for every other scanner here.
    (tmp_path / "go.mod").write_text("module example\n\ngo 1.21\n")
    (tmp_path / "main.go").write_text("package main\n")

    findings_payload = [
        {
            "tool": "joern",
            "rule_id": "asymmetric-cache-trust-go",
            "severity": "critical",
            "type": "vulnerability",
            "path": "service.go",
            "line": 117,
            "message": "real finding, must survive",
        },
        {
            "tool": "joern",
            "rule_id": "asymmetric-cache-trust-go",
            "severity": "critical",
            "type": "vulnerability",
            "path": ".worktrees/agent-1/service.go",
            "line": 117,
            "message": "duplicate under a nested worktree checkout, must be excluded",
        },
    ]

    def fake_run(cmd, **kwargs):
        if "gosrc2cpg" in cmd[0]:
            cpg_path = cmd[cmd.index("-o") + 1]
            with open(cpg_path, "w") as f:
                f.write("fake cpg")
            return _mock_run(0)
        output_path = None
        for arg in cmd:
            if arg.startswith("outputPath="):
                output_path = arg.split("=", 1)[1]
        with open(output_path, "w") as f:
            json.dump(findings_payload, f)
        return _mock_run(0)

    with patch("aletheore.static_analysis.joern_scanner.shutil.which", side_effect=lambda name: f"/usr/local/bin/{name}"), \
         patch("aletheore.static_analysis.joern_scanner.subprocess.run", side_effect=fake_run):
        result = check_joern(tmp_path)

    assert result["checked"] is True
    assert result["findings"] == [findings_payload[0]]


def test_check_joern_reports_cpg_build_failure(tmp_path):
    (tmp_path / "go.mod").write_text("module example\n\ngo 1.21\n")
    (tmp_path / "main.go").write_text("package main\n")

    with patch("aletheore.static_analysis.joern_scanner.shutil.which", side_effect=lambda name: f"/usr/local/bin/{name}"), \
         patch("aletheore.static_analysis.joern_scanner.subprocess.run", return_value=_mock_run(1, stderr="boom")):
        result = check_joern(tmp_path)

    assert result["checked"] is False
    assert "CPG build failed" in result["reason"]


def test_exclusions_trailing_slash_and_null_path_and_joern_non_list(tmp_path):
    from pathlib import Path
    from aletheore.static_analysis._exclusions import excluded_dir_names, filter_findings
    from aletheore.static_analysis.joern_scanner import _store_dataflow_paths

    (tmp_path / ".aletheore.json").write_text(json.dumps({"ignored_paths": ["vendor/"]}))
    assert "vendor" in excluded_dir_names(tmp_path)
    assert filter_findings([{"path": None}, "bad", {"path": "ok.go"}], tmp_path) == [{"path": None}, {"path": "ok.go"}]

    df = tmp_path / ".aletheore" / "dataflow.json"
    df.parent.mkdir(parents=True)
    df.write_text(json.dumps({"schema_version": 1, "paths": None, "coverage": None}))
    _store_dataflow_paths(tmp_path, [])

    (tmp_path / "go.mod").write_text("module example\n\ngo 1.21\n")
    (tmp_path / "main.go").write_text("package main\n")

    def fake_run(cmd, **kwargs):
        if "gosrc2cpg" in cmd[0]:
            Path(cmd[cmd.index("-o") + 1]).write_text("fake cpg")
            return _mock_run(0)
        for arg in cmd:
            if arg.startswith("outputPath="):
                Path(arg.split("=", 1)[1]).write_text("{}")
        return _mock_run(0)

    with patch("aletheore.static_analysis.joern_scanner.shutil.which", side_effect=lambda name: f"/usr/local/bin/{name}"), \
         patch("aletheore.static_analysis.joern_scanner.subprocess.run", side_effect=fake_run):
        res = check_joern(tmp_path)
    assert res["checked"] is False and "non-list" in res["reason"]


def test_joern_leaves_a_dataflow_file_it_cannot_read_alone(tmp_path):
    from aletheore.static_analysis.joern_scanner import _store_dataflow_paths

    stored = tmp_path / ".aletheore" / "dataflow.json"
    stored.parent.mkdir()
    stored.write_text('{"schema_version": 99, "paths": [{"tool": "imported"}]}')
    before = stored.read_text()
    _store_dataflow_paths(tmp_path, [])
    assert stored.read_text() == before
