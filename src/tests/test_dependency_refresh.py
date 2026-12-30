"""After a manifest or lock file edit the watcher checks the dependencies again, instead of keeping the last full scan's answer."""
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from aletheore.dependency_refresh import DependencyRefresher, refresh_dependency_checks
from aletheore.evidence import load_evidence, scan_repository, write_evidence
from aletheore.manifests import clear_manifest_cache

VULNERABILITIES = "aletheore.vulnerabilities.check_vulnerabilities"
LICENSES = "aletheore.licenses.check_dependency_licenses"


def _finding(package, version):
    return {"ecosystem": "PyPI", "package": package, "installed_version": version, "manifests": ["."]}


def _vulnerabilities(*findings, checked=True):
    return {"checked": checked, "reason": None if checked else "unreachable", "findings": list(findings)}


def _licenses(*findings, checked=True):
    return {**_vulnerabilities(*findings, checked=checked), "repo_license": {"category": "unknown", "detected_from": None}}


def _repo(tmp_path: Path, vulnerabilities=None, licenses=None) -> Path:
    """A repository whose last full scan found something about both packages it pinned."""
    (tmp_path / "app.py").write_text("x = 1\n")
    (tmp_path / "requirements.txt").write_text("alpha==1.0\nbeta==1.0\n")
    evidence = scan_repository(tmp_path, check_vulnerabilities=False, check_licenses=False, check_static_analysis=False)
    both = (_finding("alpha", "1.0"), _finding("beta", "1.0"))
    evidence["security"]["dependency_vulnerabilities"] = vulnerabilities or _vulnerabilities(*both)
    evidence["security"]["dependency_licenses"] = licenses or _licenses(*both)
    write_evidence(evidence, tmp_path)
    return tmp_path


def _pin(repo, text):
    (repo / "requirements.txt").write_text(text)
    clear_manifest_cache()


def _packages(repo, section="dependency_vulnerabilities"):
    return [f["package"] for f in load_evidence(repo)["security"][section]["findings"]]


def test_the_new_answers_replace_the_old_ones(tmp_path):
    repo = _repo(tmp_path)
    _pin(repo, "gamma==2.0\n")
    with patch(VULNERABILITIES, return_value=_vulnerabilities(_finding("gamma", "2.0"))), \
            patch(LICENSES, return_value=_licenses()):
        assert refresh_dependency_checks(repo)
    assert _packages(repo) == ["gamma"]
    assert _packages(repo, "dependency_licenses") == []


@pytest.mark.parametrize("allow_network", [True, False])
def test_without_an_answer_only_findings_for_removed_versions_go_and_it_says_so(tmp_path, allow_network):
    repo = _repo(tmp_path)
    _pin(repo, "alpha==1.1\nbeta==1.0\n")
    with patch(VULNERABILITIES, return_value=_vulnerabilities(checked=False)) as vulnerabilities, \
            patch(LICENSES, return_value=_licenses(checked=False)) as licenses:
        for _ in range(2):  # a second failure does not repeat the note
            assert not refresh_dependency_checks(repo, allow_network=allow_network)
    assert vulnerabilities.called is licenses.called is allow_network
    for name in ("dependency_vulnerabilities", "dependency_licenses"):
        section = load_evidence(repo)["security"][name]
        assert section["checked"] is True
        assert _packages(repo, name) == ["beta"]
        assert section["note"].count("not been checked") == 1


def test_a_check_the_last_scan_did_not_run_stays_off(tmp_path):
    repo = _repo(tmp_path, licenses=_licenses(checked=False))
    _pin(repo, "gamma==2.0\n")
    with patch(VULNERABILITIES, return_value=_vulnerabilities()) as vulnerabilities, patch(LICENSES) as licenses:
        assert refresh_dependency_checks(repo)
    assert vulnerabilities.called and not licenses.called


def test_a_check_turned_off_in_the_config_is_not_run(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".aletheore.json").write_text('{"disabled_checks": ["vulnerabilities", "licenses"]}')
    with patch(VULNERABILITIES) as vulnerabilities, patch(LICENSES) as licenses:
        assert refresh_dependency_checks(repo)
    assert not vulnerabilities.called and not licenses.called


def test_nothing_is_dropped_when_a_manifest_cannot_be_read(tmp_path):
    repo = _repo(tmp_path)
    with patch("aletheore.vulnerabilities.collect_pins", side_effect=OSError("gone")):
        refresh_dependency_checks(repo, allow_network=False)
    assert _packages(repo) == ["alpha", "beta"]


def test_an_answer_overtaken_by_a_newer_edit_is_not_written(tmp_path):
    repo = _repo(tmp_path)
    with patch(VULNERABILITIES, return_value=_vulnerabilities()), patch(LICENSES, return_value=_licenses()):
        assert refresh_dependency_checks(repo, superseded=lambda: True)
    assert _packages(repo) == ["alpha", "beta"]


def test_the_check_runs_beside_the_watcher_and_again_for_an_edit_made_meanwhile(tmp_path):
    started, release, runs = threading.Event(), threading.Event(), []

    def slow(repo_path, **kwargs):
        runs.append(kwargs["superseded"])
        started.set()
        release.wait(10)
        return True

    with patch("aletheore.dependency_refresh.refresh_dependency_checks", slow):
        refresher = DependencyRefresher(tmp_path, lambda _message: None, threading.Event())
        refresher.request()  # returns while the check is still running
        assert started.wait(10)
        assert not runs[0]()
        refresher.request()
        assert runs[0]()
        release.set()
        refresher.join(10)
    assert len(runs) == 2
    assert not refresher.needs_retry


def test_a_failed_check_is_reported_and_marked_for_another_try(tmp_path):
    messages = []
    with patch("aletheore.dependency_refresh.refresh_dependency_checks", side_effect=ValueError("bad")):
        refresher = DependencyRefresher(tmp_path, messages.append, threading.Event())
        refresher.request()
        refresher.join(10)
    assert refresher.needs_retry
    assert len(messages) == 1 and "ValueError" in messages[0]


def test_a_watched_requirements_edit_checks_again_and_a_code_edit_does_not(tmp_path):
    from tests.test_watch import _run_watch, _wait_for

    repo = _repo(tmp_path)
    with patch(VULNERABILITIES, return_value=_vulnerabilities(_finding("gamma", "2.0"))) as check, \
            patch(LICENSES, return_value=_licenses()):
        messages, stop, thread = _run_watch(repo)
        try:
            (repo / "app.py").write_text("x = 2\n")
            assert _wait_for(lambda: "evidence updated" in messages, timeout=30), messages
            assert not check.called
            (repo / "requirements.txt").write_text("gamma==2.0\n")
            assert _wait_for(lambda: "dependency checks updated" in messages, timeout=30), messages
        finally:
            stop.set()
            thread.join(timeout=6)
    assert _packages(repo) == ["gamma"]


def test_a_dependency_edit_is_not_lost_when_the_rebuild_after_it_fails(tmp_path):
    from tests.test_watch import _run_watch, _wait_for

    (tmp_path / "app.py").write_text("x = 1\n")
    with patch("aletheore.watch.rebuild", side_effect=[ValueError("half-written file"), None]) as rebuilt, \
            patch("aletheore.dependency_refresh.refresh_dependency_checks", return_value=True) as check:
        messages, stop, thread = _run_watch(tmp_path)
        try:
            (tmp_path / "requirements.txt").write_text("gamma==2.0\n")
            assert _wait_for(lambda: any("rebuild failed" in m for m in messages)), messages
            assert not check.called
            (tmp_path / "app.py").write_text("x = 2\n")
            assert _wait_for(lambda: check.called), messages
        finally:
            stop.set()
            thread.join(timeout=6)
    assert rebuilt.call_count == 2


def test_refresh_dependency_checks_skips_missing_security_sections(tmp_path, monkeypatch):
    from aletheore import dependency_refresh, evidence, repo_config

    monkeypatch.setattr(repo_config, "load_repo_config", lambda _p: {"disabled_checks": []})
    monkeypatch.setattr(evidence, "load_evidence", lambda _p: {"security": {}})
    assert dependency_refresh.refresh_dependency_checks(tmp_path, allow_network=False) is True
