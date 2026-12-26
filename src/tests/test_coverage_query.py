import pytest

from aletheore.query import CoverageTargetError, find_coverage_for_file


def _evidence(repo_root):
    return {
        "repo_path": str(repo_root),
        "coverage": {
            "format": "lcov",
            "report_path": "coverage/lcov.info",
            "files": [
                {
                    "path": "src/app.py",
                    "covered_lines": [1, 3],
                    "missed_lines": [2, 4],
                    "covered_branches": 1,
                    "missed_branches": 1,
                }
            ],
        },
    }


@pytest.mark.parametrize(
    "target",
    [
        "src/app.py",
        r".\src\app.py",
        "/runner/work/project/project/src/app.py",
        r"C:\runner\work\project\project\src\app.py",
    ],
)
def test_find_coverage_normalizes_relative_and_ci_absolute_paths(tmp_path, target):
    repo = tmp_path / "project"
    repo.mkdir()

    result = find_coverage_for_file(_evidence(repo), target)

    assert result["path"] == "src/app.py"
    assert result["line_percent"] == 50.0
    assert result["branch_percent"] == 50.0
    assert result["report_path"] == "coverage/lcov.info"


def test_find_coverage_reports_absent_evidence_and_unmatched_targets(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()

    with pytest.raises(CoverageTargetError, match="no coverage evidence recorded"):
        find_coverage_for_file({"repo_path": str(repo)}, "src/app.py")

    with pytest.raises(CoverageTargetError, match="did you mean: src/app.py"):
        find_coverage_for_file(_evidence(repo), "src/ap.py")
