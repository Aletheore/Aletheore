import errno
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from aletheore.watch import (
    EVIDENCE_WRITE_LOCK,
    _current_mtimes,
    _DebouncedHandler,
    _is_relevant,
    _reconcile_watches,
    rebuild,
    start_background_watch,
    watch,
    watching_disabled_by_env,
)

# Patched at their source modules, not on aletheore.watch: every heavy import
# in watch.py is function-local so that `aletheore --help` does not drag in
# lancedb (see test_cli.py's import-weight guard). A function-local import
# resolves the patched attribute at call time, so this works and the module
# stays cheap to import.


def _git_repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=tmp_path, check=True)
    (tmp_path / "app.py").write_text("def f():\n    return 1\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return tmp_path


@pytest.mark.parametrize(
    "path, relevant",
    [
        ("app.py", True),
        ("pkg/mod.ts", True),
        ("main.go", True),
        # The loop-breaker: a scan writes air.json, air.toon, scan-cache.json,
        # a history snapshot and the LanceDB index in here. Without this
        # exclusion the rebuild's own output retriggers the watcher forever.
        (".aletheore/air.json", False),
        (".aletheore/index.lancedb/chunks.lance/data.bin", False),
        (".aletheore/history/2026-01-01.json", False),
        ("node_modules/x/index.js", False),
        (".git/COMMIT_EDITMSG", False),
        ("README.md", False),
        ("image.png", False),
    ],
)
def test_only_source_files_outside_aletheore_are_relevant(tmp_path, path, relevant):
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")
    assert _is_relevant(tmp_path, target) is relevant


def test_a_burst_of_saves_becomes_one_rebuild(tmp_path):
    """Format-on-save across a package, a branch checkout, or a rebase is
    hundreds of events within a second. Each must not be its own rebuild."""
    handler = _DebouncedHandler(tmp_path)

    for index in range(50):
        target = tmp_path / f"f{index}.py"
        target.write_text("x")
        handler.on_any_event(type("E", (), {"is_directory": False, "src_path": str(target)})())

    # Still settling: nothing handed over yet.
    assert handler.take_settled_batch(debounce_seconds=5.0) is None

    batch = handler.take_settled_batch(debounce_seconds=0.0)
    assert batch is not None and len(batch) == 50
    # Drained, so the next cycle does not rebuild the same batch again.
    assert handler.take_settled_batch(debounce_seconds=0.0) is None


def test_a_move_records_both_ends(tmp_path):
    """One file left a path and another arrived at one; both matter."""
    handler = _DebouncedHandler(tmp_path)
    (tmp_path / "old.py").write_text("x")
    (tmp_path / "new.py").write_text("x")

    handler.on_any_event(
        type("E", (), {
            "is_directory": False,
            "src_path": str(tmp_path / "old.py"),
            "dest_path": str(tmp_path / "new.py"),
        })()
    )

    batch = handler.take_settled_batch(debounce_seconds=0.0)
    assert {path.name for path in batch} == {"old.py", "new.py"}


def test_current_mtimes_covers_only_relevant_files(tmp_path):
    """Same relevance rule as _is_relevant, applied to a full walk rather
    than one path at a time."""
    (tmp_path / "app.py").write_text("x")
    (tmp_path / "README.md").write_text("x")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("x")
    aletheore_dir = tmp_path / ".aletheore"
    aletheore_dir.mkdir()
    (aletheore_dir / "air.json").write_text("x")

    mtimes = _current_mtimes(tmp_path)

    assert {path.name for path in mtimes} == {"app.py"}


def test_current_mtimes_never_descends_into_an_ignored_directory(tmp_path):
    """os.walk with dirnames pruned in place, not Path.rglob("*") plus a
    post-filter - node_modules and its contents must never be handed to
    os.walk's own traversal at all, not visited and then discarded."""
    import os as os_module

    (tmp_path / "app.py").write_text("x")
    deep = tmp_path / "node_modules" / "pkg"
    deep.mkdir(parents=True)
    (deep / "index.js").write_text("x")

    visited_dirs = []
    real_walk = os_module.walk

    def spying_walk(*args, **kwargs):
        for dirpath, dirnames, filenames in real_walk(*args, **kwargs):
            visited_dirs.append(dirpath)
            yield dirpath, dirnames, filenames

    with patch("aletheore.watch.os.walk", spying_walk):
        _current_mtimes(tmp_path)

    assert not any("node_modules" in d for d in visited_dirs)


def test_a_rebuilds_own_read_of_an_unchanged_file_is_not_a_real_change(tmp_path):
    """The actual regression this module hit in CI: rebuild() reads every
    watched file, and on Linux that read alone is a real filesystem event
    (inotify's IN_OPEN, or an atime-only IN_ATTRIB) - indistinguishable from
    a genuine write once watchdog turns it into a FileModifiedEvent, and
    path-based filtering alone cannot tell them apart since the path is a
    legitimately-watched source file either way. Reproduced here without
    needing a real observer: the file's mtime does not move just because it
    was read, so a same-mtime event for a path already in the baseline must
    settle to no rebuild rather than a real one."""
    target = tmp_path / "app.py"
    target.write_text("original")
    handler = _DebouncedHandler(tmp_path)  # baseline captured here

    # Simulates rebuild() opening app.py to read it - no write, so no mtime
    # change - followed by the spurious event that read alone can produce.
    handler.on_any_event(
        type("E", (), {"is_directory": False, "src_path": str(target)})()
    )

    assert handler.take_settled_batch(debounce_seconds=0.0) is None


def test_a_genuine_edit_after_a_read_only_event_still_triggers(tmp_path):
    """The filter must not overcorrect: content that actually changes has to
    win even after a same-mtime false positive was already dismissed once
    for that same path."""
    target = tmp_path / "app.py"
    target.write_text("original")
    handler = _DebouncedHandler(tmp_path)

    handler.on_any_event(type("E", (), {"is_directory": False, "src_path": str(target)})())
    assert handler.take_settled_batch(debounce_seconds=0.0) is None  # read-only, dismissed

    time.sleep(0.01)  # mtime resolution guard, not a debounce wait
    target.write_text("actually different")
    handler.on_any_event(type("E", (), {"is_directory": False, "src_path": str(target)})())

    batch = handler.take_settled_batch(debounce_seconds=0.0)
    assert batch is not None and {path.name for path in batch} == {"app.py"}


def test_a_deleted_file_is_always_a_real_change(tmp_path):
    """Nothing left to compare a missing file's mtime against, so a delete
    is trusted rather than silently dropped."""
    target = tmp_path / "app.py"
    target.write_text("x")
    handler = _DebouncedHandler(tmp_path)
    target.unlink()

    handler.on_any_event(type("E", (), {"is_directory": False, "src_path": str(target)})())

    batch = handler.take_settled_batch(debounce_seconds=0.0)
    assert batch is not None and {path.name for path in batch} == {"app.py"}


def test_rebuild_refreshes_evidence_and_skips_the_slow_checks(tmp_path):
    """Vulnerability, license and history checks are network- and
    history-bound, take seconds to minutes, and do not change because a
    function body was edited. Same reasoning extends to architecture
    analysis (clustering + layer violations) and git hotspots: both are
    driven by the import graph and commit history, neither of which moves
    when a function body is edited, and clustering alone measured at 1.9s
    on a 42-module repo - the dominant cost of an incremental rebuild by
    far, confirmed by direct profiling, not estimated."""
    repo = _git_repo(tmp_path)
    (repo / "app.py").write_text("def f():\n    return 1\n\ndef added_later():\n    return 2\n")

    with patch("aletheore.evidence.scan_repository", wraps=None) as scan:
        scan.return_value = {"repository": {"modules": []}}
        with patch("aletheore.evidence.write_evidence"):
            rebuild(repo, lambda _message: None)

    assert scan.call_args.kwargs == {
        "check_vulnerabilities": False,
        "check_licenses": False,
        "scan_git_history": False,
        "analyze_architecture": False,
        "check_hotspots": False,
        "map_call_edges": False,
        "check_static_analysis": False,
        "edit_gitignore": True,
    }


def test_rebuild_carries_forward_the_last_real_architecture_analysis(tmp_path):
    """Flash Review on #517 caught this: scan_repository's skipped-analysis
    placeholder for clusters/cross_cluster_edges/layer_violations was being
    written as-is on every watch rebuild, discarding the last real full
    scan's architecture data instead of preserving it - so a dashboard or
    MCP server reading evidence mid-watch-session saw "no architecture" for
    the entire session rather than the last known-good state."""
    from aletheore.evidence import load_evidence, scan_repository, write_evidence

    repo = _git_repo(tmp_path)
    (repo / "b.py").write_text("import app\n")

    # A real full scan, exactly as `aletheore scan` would produce - this is
    # the "last known-good" architecture data rebuild() must preserve.
    full_evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    write_evidence(full_evidence, repo)
    assert "checked" not in full_evidence["architecture"]["layer_violations"], (
        "a real detect_layer_violations() result has no 'checked' key - only the "
        "skipped-analysis placeholder does, so its presence below would mean the "
        "placeholder leaked through instead of the real prior value"
    )

    (repo / "app.py").write_text("def f():\n    return 1\n\ndef added_later():\n    return 2\n")
    rebuild(repo, lambda _message: None)

    after = load_evidence(repo)
    assert after["architecture"]["clusters"] == full_evidence["architecture"]["clusters"]
    assert (
        after["architecture"]["cross_cluster_edges"]
        == full_evidence["architecture"]["cross_cluster_edges"]
    )
    assert "checked" not in after["architecture"]["layer_violations"]
    assert (
        after["architecture"]["layer_violations"]["convention_detected"]
        == full_evidence["architecture"]["layer_violations"]["convention_detected"]
    )


def test_rebuild_carries_forward_hotspots_too(tmp_path):
    from aletheore.evidence import load_evidence, scan_repository, write_evidence

    repo = _git_repo(tmp_path)
    full_evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    write_evidence(full_evidence, repo)
    assert "hotspots" in full_evidence["git"]

    (repo / "app.py").write_text("def f():\n    return 1\n\ndef added_later():\n    return 2\n")
    rebuild(repo, lambda _message: None)

    after = load_evidence(repo)
    assert after["git"]["hotspots"] == full_evidence["git"]["hotspots"]


def test_rebuild_carries_forward_vulnerabilities_and_licenses(tmp_path):
    """Same gap class as the architecture carry-forward above, found by the
    backward PR-gap audit that followed #518: rebuild() passes
    check_vulnerabilities=False/check_licenses=False, and without carrying
    the last real scan's values forward, a real repo with real findings
    would show "0 vulnerabilities" / "no license data" for an entire watch
    session - verified directly against a fake-but-real 32-finding
    vulnerability result, not assumed from reading the code."""
    from aletheore.evidence import load_evidence, scan_repository, write_evidence

    repo = _git_repo(tmp_path)

    fake_vulnerabilities = {
        "checked": True,
        "reason": None,
        "findings": [{"package": "django", "severity": "high", "id": "CVE-2024-FAKE"}] * 32,
    }
    fake_licenses = {
        "checked": True,
        "reason": None,
        "repo_license": {"category": "permissive", "detected_from": "LICENSE"},
        "findings": [{"package": "some-gpl-pkg", "license": "GPL-3.0"}],
    }
    with patch(
        "aletheore.evidence.check_dependency_vulnerabilities", return_value=fake_vulnerabilities
    ), patch("aletheore.evidence.check_dependency_licenses", return_value=fake_licenses):
        full_evidence = scan_repository(repo, check_vulnerabilities=True, check_licenses=True)
    write_evidence(full_evidence, repo)
    assert len(full_evidence["security"]["dependency_vulnerabilities"]["findings"]) == 32

    (repo / "app.py").write_text("def f():\n    return 1\n\ndef added_later():\n    return 2\n")
    rebuild(repo, lambda _message: None)

    after = load_evidence(repo)
    assert after["security"]["dependency_vulnerabilities"]["checked"] is True
    assert len(after["security"]["dependency_vulnerabilities"]["findings"]) == 32
    assert after["security"]["dependency_licenses"]["checked"] is True
    assert len(after["security"]["dependency_licenses"]["findings"]) == 1


def test_rebuild_carries_forward_git_history_secrets_but_keeps_working_tree_findings_fresh(
    tmp_path,
):
    """scan_git_history=False resets history_findings to empty on every
    rebuild (evidence.py's own skip-default), the same failure shape as
    vulnerabilities/licenses above - a real secret committed then removed
    (only git history has it, verified via a real `find_secrets_in_history`
    call, not mocked) must survive an incremental rebuild. The working-tree
    half of secrets_data must NOT be carried forward alongside it - that
    part is real and fresh on every rebuild regardless of
    scan_git_history, so reusing an older run's would discard what THIS
    run actually found in favor of a stale value, backwards from the
    point of carry-forward."""
    from aletheore.evidence import load_evidence, scan_repository, write_evidence

    repo = _git_repo(tmp_path)
    (repo / "config.py").write_text('AWS_KEY = "AKIAIOSFODNN7EXAMPLE"\n')
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "oops, committed a key"], cwd=repo, check=True, capture_output=True
    )
    (repo / "config.py").write_text("AWS_KEY = None  # removed\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "remove key"], cwd=repo, check=True, capture_output=True)

    full_evidence = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False, scan_git_history=True
    )
    write_evidence(full_evidence, repo)
    assert len(full_evidence["security"]["secrets"]["history_findings"]) == 1

    rebuild(repo, lambda _message: None)

    after = load_evidence(repo)
    assert len(after["security"]["secrets"]["history_findings"]) == 1
    # The key was removed from the working tree before either scan, so an
    # empty list here is the real, fresh, correct result for THIS run -
    # not a leftover from carrying forward the wrong half of secrets_data.
    assert after["security"]["secrets"]["findings"] == []


def test_rebuild_carries_forward_a_clean_git_history_scan_not_just_a_dirty_one(tmp_path):
    """Flash Review finding on this PR: gating the carry-forward on
    non-empty history_findings meant a real prior scan that walked commit
    history and found ZERO secrets (a normal, common, and entirely valid
    outcome) was indistinguishable from "never scanned" - the placeholder's
    history_scanned_commits: 0 stood after rebuild, falsely implying
    history was never checked. A clean scan (commits > 0, findings == [])
    must still carry its real history_scanned_commits forward."""
    from aletheore.evidence import load_evidence, scan_repository, write_evidence

    repo = _git_repo(tmp_path)
    (repo / "app.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "no secrets here"], cwd=repo, check=True, capture_output=True
    )

    full_evidence = scan_repository(
        repo, check_vulnerabilities=False, check_licenses=False, scan_git_history=True
    )
    write_evidence(full_evidence, repo)
    assert full_evidence["security"]["secrets"]["history_scanned_commits"] > 0
    assert full_evidence["security"]["secrets"]["history_findings"] == []

    rebuild(repo, lambda _message: None)

    after = load_evidence(repo)
    assert after["security"]["secrets"]["history_scanned_commits"] > 0
    assert after["security"]["secrets"]["history_findings"] == []


def test_rebuild_leaves_the_skip_placeholder_when_no_prior_scan_exists(tmp_path):
    """No .aletheore/air.json to carry forward from yet - the placeholder
    from scan_repository's analyze_architecture=False must stand, not
    crash trying to read evidence that was never written."""
    from aletheore.evidence import load_evidence

    repo = _git_repo(tmp_path)
    rebuild(repo, lambda _message: None)

    after = load_evidence(repo)
    assert after["architecture"]["clusters"] == []
    assert after["architecture"]["layer_violations"]["checked"] is False
    assert after["security"]["dependency_vulnerabilities"]["checked"] is False
    assert after["security"]["dependency_licenses"]["checked"] is False
    assert after["security"]["secrets"]["history_findings"] == []


def test_rebuild_does_not_carry_forward_an_unchecked_prior_vulnerability_scan(tmp_path):
    """A prior scan that itself skipped vulnerability checking has nothing
    real to offer - carrying its checked=False placeholder forward would be
    a no-op at best and confusing at worst (a stale "reason" string from an
    older run). This run's own fresh placeholder must stand instead."""
    from aletheore.evidence import load_evidence, scan_repository, write_evidence

    repo = _git_repo(tmp_path)
    full_evidence = scan_repository(repo, check_vulnerabilities=False, check_licenses=False)
    write_evidence(full_evidence, repo)
    assert full_evidence["security"]["dependency_vulnerabilities"]["checked"] is False

    rebuild(repo, lambda _message: None)

    after = load_evidence(repo)
    assert after["security"]["dependency_vulnerabilities"]["checked"] is False
    assert after["security"]["dependency_vulnerabilities"]["reason"] == "skipped (--no-check-vulnerabilities)"


def test_rebuild_does_not_build_a_first_index_unasked(tmp_path):
    """Building a first index embeds every chunk - it needs a provider and
    real time. Starting that because someone edited a file would surprise."""
    repo = _git_repo(tmp_path)

    with patch("aletheore.search_index.build_index") as build:
        rebuild(repo, lambda _message: None)

    build.assert_not_called()


def test_rebuild_refreshes_an_index_that_already_exists(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / ".aletheore" / "index.lancedb").mkdir(parents=True)

    with patch("aletheore.search_index.build_index", return_value=7) as build:
        messages: list[str] = []
        rebuild(repo, messages.append)

    build.assert_called_once()
    assert "index updated (7 chunks)" in messages


def test_rebuild_passes_allow_hosted_through_to_build_index(tmp_path):
    # Real gap found by an independent Strix pentest pass (2026-10-15):
    # rebuild() used to call build_index(repo_path, evidence) with no
    # allow_hosted argument at all, so a watcher-triggered reindex always
    # got build_index's own allow_hosted=True default regardless of
    # whether the MCP operator actually granted `external` - a saved
    # managed-audit token meant every edit-triggered reindex sent changed
    # source chunks to Aletheore's hosted embedding service even when
    # `external` was denied. build_server now always passes the
    # operator's real grant through ensure_watcher -> start_background_watch
    # -> BackgroundWatcher -> watch() -> here.
    repo = _git_repo(tmp_path)
    (repo / ".aletheore" / "index.lancedb").mkdir(parents=True)

    with patch("aletheore.search_index.build_index", return_value=0) as build:
        rebuild(repo, lambda _message: None, allow_hosted=False)

    assert build.call_args.kwargs["allow_hosted"] is False


def test_an_unreachable_embedder_does_not_end_the_watch(tmp_path):
    """Evidence is already current, which is most of the value, and the next
    edit retries."""
    repo = _git_repo(tmp_path)
    (repo / ".aletheore" / "index.lancedb").mkdir(parents=True)

    with patch("aletheore.search_index.build_index", side_effect=RuntimeError("ollama down")):
        messages: list[str] = []
        rebuild(repo, messages.append)

    assert any("index not updated" in message for message in messages)
    assert any("evidence updated" in message for message in messages)


def test_watch_rebuilds_on_a_real_edit_and_does_not_retrigger_itself(tmp_path):
    """The end-to-end property that matters: a rebuild writes into
    .aletheore/, and those writes must not start another rebuild."""
    repo = _git_repo(tmp_path)
    messages: list[str] = []
    stop = threading.Event()
    thread = threading.Thread(
        target=watch, args=(repo, messages.append),
        kwargs={"debounce_seconds": 0.3, "stop": stop}, daemon=True,
    )
    thread.start()
    time.sleep(1.0)

    (repo / "app.py").write_text("def f():\n    return 2\n\ndef brand_new():\n    return 3\n")
    # Wait for the rebuild to finish rather than sleeping a fixed time: a busy
    # CI runner (Windows) can take longer than any fixed guess, and the late
    # "evidence updated" then landed inside the quiet window below and read as
    # a retrigger. The retrigger check only starts once the rebuild is done.
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline and not any("evidence updated" in m for m in messages):
        time.sleep(0.1)
    settled = len(messages)
    time.sleep(3.0)

    stop.set()
    thread.join(timeout=6)

    assert any("evidence updated" in message for message in messages)
    assert len(messages) == settled, f"watcher retriggered on its own writes: {messages[settled:]}"


def test_a_failing_scan_does_not_end_the_session(tmp_path):
    """A half-written file or a syntax error mid-keystroke should not end a
    session that the next save would fix."""
    repo = _git_repo(tmp_path)
    messages: list[str] = []
    stop = threading.Event()

    with patch("aletheore.evidence.scan_repository", side_effect=RuntimeError("bad parse")):
        thread = threading.Thread(
            target=watch, args=(repo, messages.append),
            kwargs={"debounce_seconds": 0.3, "stop": stop}, daemon=True,
        )
        thread.start()
        time.sleep(0.8)
        (repo / "app.py").write_text("def broken(:\n")
        time.sleep(3.0)
        alive = thread.is_alive()
        stop.set()
        thread.join(timeout=6)

    assert alive, "watch exited on a failed rebuild"
    assert any("rebuild failed" in message for message in messages)


# --- the background watcher the MCP server starts -------------------------


def _repo_with_evidence(tmp_path: Path) -> Path:
    """A git repo with a real prior scan on disk: the watcher only starts when
    there is evidence to keep current."""
    from aletheore.evidence import scan_repository, write_evidence

    repo = _git_repo(tmp_path)
    evidence = scan_repository(
        repo,
        check_vulnerabilities=False,
        check_licenses=False,
        scan_git_history=False,
        check_static_analysis=False,
    )
    write_evidence(evidence, repo)
    return repo


def _read_air_json(repo: Path) -> dict:
    """Reads air.json while a background rebuild may be replacing it.

    Evidence writes are atomic (os.replace), but on Windows a reader that
    opens the file in the instant MoveFileEx is swapping it in gets
    PermissionError - the same transient the writer itself retries (see
    aletheore.evidence). A test polling the file while the watcher rebuilds
    is exactly such a reader, so give it the same short retry instead of
    letting a harmless race fail the test."""
    import json

    path = repo / ".aletheore" / "air.json"
    deadline = time.monotonic() + 5.0
    while True:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def _function_names(repo: Path) -> set[str]:
    evidence = _read_air_json(repo)
    return {
        function["name"]
        for module in evidence["repository"]["modules"]
        for function in module["symbols"]["functions"]
    }


def _wait_for(predicate, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize(
    "value, disabled",
    [
        ("0", True),
        ("false", True),
        ("FALSE", True),
        (" off ", True),
        ("no", True),
        ("1", False),
        ("true", False),
        ("", False),
        # A typo must not silently flip the default either way.
        ("disable", False),
        ("of", False),
    ],
)
def test_the_env_var_only_disables_watching_on_an_explicit_falsy_value(value, disabled):
    assert watching_disabled_by_env({"ALETHEORE_MCP_WATCH": value}) is disabled


def test_the_env_var_unset_leaves_watching_on():
    assert watching_disabled_by_env({}) is False


def test_background_watch_does_not_start_without_evidence_and_says_so(tmp_path):
    repo = _git_repo(tmp_path)
    messages: list[str] = []

    assert start_background_watch(repo, messages.append) is None

    assert any("no evidence yet" in message for message in messages)


def test_background_watch_declines_a_repository_over_the_file_limit_and_says_so(tmp_path):
    repo = _repo_with_evidence(tmp_path)
    (repo / "b.py").write_text("x = 1\n")
    (repo / "c.py").write_text("y = 2\n")
    messages: list[str] = []

    watcher = start_background_watch(repo, messages.append, max_files=2)

    # The size check happens on the watcher's own thread, so the caller (the MCP
    # server, before it can answer its client) is never held up walking a huge
    # tree; the refusal arrives as a report and as `declined`.
    assert watcher is not None
    assert _wait_for(lambda: watcher.declined, timeout=10)
    assert _wait_for(lambda: not watcher.running, timeout=10)
    assert any("more than 2 source files" in message for message in messages)
    assert not any(message.startswith("watching ") for message in messages)
    # Declining gave the repository back rather than holding its lock forever.
    retry = start_background_watch(repo, [].append, debounce_seconds=0.2)
    assert retry is not None
    retry.stop()


def test_the_file_walk_gives_up_early_past_its_limit(tmp_path):
    for name in ("a", "b", "c", "d"):
        (tmp_path / f"{name}.py").write_text("x = 1\n")

    assert _current_mtimes(tmp_path, limit=3) is None
    assert len(_current_mtimes(tmp_path, limit=4)) == 4
    assert len(_current_mtimes(tmp_path)) == 4


def test_starting_a_watcher_returns_without_walking_the_tree(tmp_path):
    """A huge repository must not delay the MCP server's startup: the walk that
    sizes it runs on the watcher thread, so start_background_watch returns
    before it finishes."""
    repo = _repo_with_evidence(tmp_path)
    release = threading.Event()

    def slow_walk(_repo, limit=None):
        release.wait(timeout=10)
        return {}

    with patch("aletheore.watch._current_mtimes", side_effect=slow_walk):
        started = time.monotonic()
        watcher = start_background_watch(repo, [].append, debounce_seconds=0.2)
        elapsed = time.monotonic() - started
        assert watcher is not None
        assert elapsed < 1.0, f"start_background_watch blocked for {elapsed:.1f}s"
        release.set()
        watcher.stop()


def test_only_one_watcher_runs_per_repository_and_the_lock_is_released_on_stop(tmp_path):
    repo = _repo_with_evidence(tmp_path)
    first_messages: list[str] = []
    second_messages: list[str] = []

    first = start_background_watch(repo, first_messages.append, debounce_seconds=0.2)
    assert first is not None
    try:
        second = start_background_watch(repo, second_messages.append, debounce_seconds=0.2)
        assert second is None
        assert any("already watching" in message for message in second_messages)
    finally:
        first.stop()

    third = start_background_watch(repo, [].append, debounce_seconds=0.2)
    assert third is not None
    third.stop()


def test_background_watch_announces_itself_and_how_to_turn_it_off(tmp_path):
    repo = _repo_with_evidence(tmp_path)
    messages: list[str] = []

    watcher = start_background_watch(repo, messages.append, debounce_seconds=0.2)
    assert watcher is not None
    try:
        assert _wait_for(lambda: any(message.startswith("watching ") for message in messages), timeout=10)
    finally:
        watcher.stop()

    announcement = next(message for message in messages if message.startswith("watching "))
    assert "--no-watch" in announcement
    assert "ALETHEORE_MCP_WATCH=0" in announcement
    # "Ctrl-C to stop" is the foreground command's line and would be false here.
    assert "Ctrl-C" not in announcement


def test_background_watch_refreshes_evidence_after_an_edit(tmp_path):
    repo = _repo_with_evidence(tmp_path)
    assert "brand_new" not in _function_names(repo)

    watcher = start_background_watch(repo, [].append, debounce_seconds=0.3)
    assert watcher is not None
    try:
        time.sleep(1.0)
        (repo / "app.py").write_text("def f():\n    return 2\n\ndef brand_new():\n    return 3\n")
        assert _wait_for(lambda: "brand_new" in _function_names(repo)), "evidence never refreshed"
    finally:
        watcher.stop()


def test_a_rebuild_waits_for_whoever_holds_the_evidence_write_lock(tmp_path):
    """The MCP scan and index tools take this same lock, so an agent-triggered
    scan and a background rebuild can never write .aletheore/ together."""
    repo = _repo_with_evidence(tmp_path)

    watcher = start_background_watch(repo, [].append, debounce_seconds=0.3)
    assert watcher is not None
    try:
        time.sleep(1.0)
        with EVIDENCE_WRITE_LOCK:
            (repo / "app.py").write_text("def f():\n    return 2\n\ndef held_back():\n    return 3\n")
            time.sleep(2.0)
            assert "held_back" not in _function_names(repo), "rebuild ran while the lock was held"
        assert _wait_for(lambda: "held_back" in _function_names(repo)), "rebuild never ran after release"
    finally:
        watcher.stop()


def test_a_watcher_that_dies_says_so_and_frees_the_lock(tmp_path):
    repo = _repo_with_evidence(tmp_path)
    messages: list[str] = []

    with patch("aletheore.watch.watch", side_effect=OSError("inotify watch limit reached")):
        watcher = start_background_watch(repo, messages.append, debounce_seconds=0.2)
        assert watcher is not None
        assert _wait_for(lambda: any("file watching stopped" in message for message in messages), timeout=10)
        watcher._thread.join(timeout=5)

    assert any("inotify watch limit reached" in message for message in messages)
    # The dead watcher gave the repository back.
    again = start_background_watch(repo, [].append, debounce_seconds=0.2)
    assert again is not None
    again.stop()


# --- operating-system and filesystem differences ---------------------------
#
# The only OS-specific code in the watcher is watch._os_lock (fcntl.flock on
# POSIX, msvcrt.locking on Windows). These patch that one function, so the
# same assertions run identically on Linux, macOS and Windows CI.


@pytest.mark.parametrize(
    "error",
    [
        BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable"),
        PermissionError(errno.EACCES, "Permission denied"),  # Windows' report of a held region
        OSError(errno.EDEADLK, "Resource deadlock avoided"),
    ],
)
def test_real_lock_contention_means_another_watcher_is_running(tmp_path, error):
    repo = _repo_with_evidence(tmp_path)
    messages: list[str] = []

    with patch("aletheore.watch._os_lock", side_effect=error):
        assert start_background_watch(repo, messages.append, debounce_seconds=0.2) is None

    assert any("already watching" in message for message in messages)


# Symbolic errno names, never numbers: the numbers differ by operating system
# (37 is ENOLCK on Linux but EALREADY on macOS, where Python turns it into a
# BlockingIOError), which is exactly the kind of difference these tests exist for.
@pytest.mark.parametrize(
    "error",
    [
        OSError(errno.ENOLCK, "No locks available"),
        OSError(getattr(errno, "ENOTSUP", errno.EINVAL), "Operation not supported"),
    ],
)
def test_a_filesystem_that_cannot_lock_still_gets_a_watcher_and_no_false_claim(tmp_path, error):
    """NFS without a lock daemon, some container bind mounts and WSL's Windows
    drives cannot lock. That must not be reported as "another process is
    watching" and must not leave the user without a watcher: evidence writes
    are atomic, so watching without exclusion is safe."""
    repo = _repo_with_evidence(tmp_path)
    messages: list[str] = []

    with patch("aletheore.watch._os_lock", side_effect=error):
        watcher = start_background_watch(repo, messages.append, debounce_seconds=0.2)
        assert watcher is not None
        try:
            assert _wait_for(lambda: any(m.startswith("watching ") for m in messages), timeout=10)
        finally:
            watcher.stop()

    assert not any("already watching" in message for message in messages)


def test_an_unwritable_evidence_directory_is_reported_as_that(tmp_path):
    repo = _repo_with_evidence(tmp_path)
    messages: list[str] = []

    real_open = open

    def refuse_lock_file(path, *args, **kwargs):
        if str(path).endswith("watch.lock"):
            raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)

    with patch("builtins.open", side_effect=refuse_lock_file):
        assert start_background_watch(repo, messages.append, debounce_seconds=0.2) is None

    assert any("cannot write to .aletheore/" in message for message in messages)
    assert not any("already watching" in message for message in messages)


def test_the_lock_is_an_ordinary_file_in_the_evidence_directory(tmp_path):
    """No pid file, no stale-lock cleanup: the OS drops the lock with the process."""
    repo = _repo_with_evidence(tmp_path)

    watcher = start_background_watch(repo, [].append, debounce_seconds=0.2)
    assert watcher is not None
    try:
        assert (repo / ".aletheore" / "watch.lock").is_file()
    finally:
        watcher.stop()


def test_stopping_during_a_rebuild_keeps_the_repository_lock_until_the_thread_ends(tmp_path):
    """stop() gives up waiting after its timeout, but a rebuild can be much
    longer. Releasing the lock then would let another process rebuild while this
    thread is still writing .aletheore/."""
    repo = _repo_with_evidence(tmp_path)
    in_rebuild = threading.Event()
    finish_rebuild = threading.Event()

    def slow_rebuild(_repo, _report, **_kwargs):
        in_rebuild.set()
        finish_rebuild.wait(timeout=20)

    with patch("aletheore.watch.rebuild", side_effect=slow_rebuild):
        watcher = start_background_watch(repo, [].append, debounce_seconds=0.2)
        assert watcher is not None
        time.sleep(1.0)
        (repo / "app.py").write_text("def f():\n    return 2\n\ndef changed():\n    return 3\n")
        assert in_rebuild.wait(timeout=15), "the rebuild never started"

        watcher.stop(timeout=0.5)  # returns while the rebuild is still running
        assert watcher.running

        second_messages: list[str] = []
        assert start_background_watch(repo, second_messages.append, debounce_seconds=0.2) is None
        assert any("already watching" in message for message in second_messages)

        finish_rebuild.set()
        assert _wait_for(lambda: not watcher.running, timeout=15)

    # Once the thread has really ended the repository is free again.
    again = start_background_watch(repo, [].append, debounce_seconds=0.2)
    assert again is not None
    again.stop()


def test_reconcile_watches_adds_new_dirs_and_calls_schedule(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    watched: set[Path] = set()
    scheduled: list[Path] = []
    _reconcile_watches({a, b}, watched, scheduled.append)
    assert watched == {a, b}
    assert sorted(scheduled) == sorted([a, b])


def test_reconcile_watches_prunes_a_dir_that_disappeared(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    watched = {a, b}
    _reconcile_watches({a}, watched, lambda path: None)
    assert watched == {a}


def test_reconcile_watches_treats_a_recreated_dir_as_new_again(tmp_path):
    # The real bug this guards against: a top-level dir is deleted (pruned
    # out of `watched` by a prior reconcile call) and later recreated under
    # the same name - it must be scheduled again, not silently skipped
    # because `watched` was never told it disappeared in between.
    a = tmp_path / "a"
    watched = {a}
    _reconcile_watches(set(), watched, lambda path: None)
    assert watched == set()
    scheduled: list[Path] = []
    _reconcile_watches({a}, watched, scheduled.append)
    assert scheduled == [a]
    assert watched == {a}


def test_reconcile_watches_does_not_mark_watched_if_schedule_fails(tmp_path):
    a = tmp_path / "a"
    watched: set[Path] = set()

    def failing_schedule(_path):
        raise OSError("vanished again")

    _reconcile_watches({a}, watched, failing_schedule)
    assert watched == set(), "a dir whose schedule() call raised must not be recorded as watched"


def test_reconcile_watches_retries_a_previously_failed_dir_on_the_next_call(tmp_path):
    a = tmp_path / "a"
    watched: set[Path] = set()
    _reconcile_watches({a}, watched, lambda path: (_ for _ in ()).throw(OSError("gone")))
    assert watched == set()
    scheduled: list[Path] = []
    _reconcile_watches({a}, watched, scheduled.append)
    assert scheduled == [a]
    assert watched == {a}


def test_rebuild_keeps_editing_gitignore_by_default_and_passes_the_switch_through(tmp_path):
    repo = _git_repo(tmp_path)
    with patch("aletheore.evidence.scan_repository") as scan, patch("aletheore.evidence.write_evidence") as write:
        scan.return_value = {"repository": {"modules": []}}
        rebuild(repo, lambda _message: None)
        assert scan.call_args.kwargs.get("edit_gitignore", True) is True
        assert write.call_args.kwargs.get("edit_gitignore", True) is True
        rebuild(repo, lambda _message: None, edit_gitignore=False)
        assert scan.call_args.kwargs["edit_gitignore"] is False
        assert write.call_args.kwargs["edit_gitignore"] is False


def test_rebuild_without_gitignore_edit_leaves_gitignore_alone(tmp_path):
    repo = _git_repo(tmp_path)
    rebuild(repo, lambda _message: None, edit_gitignore=False)
    assert (repo / ".aletheore" / "air.json").is_file()
    assert not (repo / ".gitignore").exists()
    rebuild(repo, lambda _message: None)  # the default (watch command, MCP server) still hides .aletheore/
    assert ".aletheore" in (repo / ".gitignore").read_text()


# Shield's detached refresh (python -m aletheore.shield.refresh) re-scans with watch.rebuild, but Shield promises
# never to touch the user's .gitignore (it hides .aletheore/ through .git/info/exclude instead).


def test_shield_refresh_never_creates_a_gitignore(tmp_path):
    from aletheore.shield import refresh

    repo = _git_repo(tmp_path)
    assert refresh.main([str(repo)]) == 0
    assert (repo / ".aletheore" / "air.json").is_file()
    assert not (repo / ".gitignore").exists()


def test_shield_refresh_leaves_a_tracked_gitignore_unchanged(tmp_path):
    from aletheore.shield import refresh

    repo = _git_repo(tmp_path)
    (repo / ".gitignore").write_text("*.log\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "ignore"], cwd=repo, check=True)
    assert refresh.main([str(repo)]) == 0
    assert (repo / ".gitignore").read_text() == "*.log\n"
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
    assert ".gitignore" not in status


def _call_repo(tmp_path):
    from aletheore.evidence import scan_repository, write_evidence

    repo = tmp_path / "calls"
    repo.mkdir()
    (repo / "b.py").write_text("class Box:\n    def get(self):\n        return 1\n\n\ndef fb():\n    return 1\n\n\ndef old():\n    return 2\n")
    (repo / "a.py").write_text("from b import Box, fb, old\n\n\ndef fa():\n    old()\n    return fb()\n\n\ndef use():\n    box = Box()\n    return box.get()\n")
    write_evidence(scan_repository(repo, check_vulnerabilities=False, check_licenses=False, check_static_analysis=False), repo)
    return repo


def _impact(repo, target):
    from aletheore.change_impact import change_impact
    from aletheore.evidence import load_evidence

    return change_impact(load_evidence(repo), repo, targets=[target])


def test_rebuild_keeps_the_call_graph_and_says_when_it_was_read(tmp_path):
    from aletheore.evidence import load_evidence

    repo = _call_repo(tmp_path)
    full = load_evidence(repo)
    (repo / "a.py").write_text((repo / "a.py").read_text() + "# edited\n")
    for _ in range(2):  # a second rebuild must still name the full scan, not the first rebuild
        rebuild(repo, lambda _message: None)
    section = load_evidence(repo)["repository"]["call_graph"]
    assert section["edges"] == full["repository"]["call_graph"]["edges"]
    assert section["carried_from"] == full["scanned_at"]
    result = _impact(repo, "b.py:fb")
    assert [c["symbol"] for c in result["callers"]["callers"]] == ["fa"]
    assert any(full["scanned_at"] in limit for limit in result["limits"])


def test_carried_calls_follow_functions_that_moved(tmp_path):
    repo = _call_repo(tmp_path)
    (repo / "b.py").write_text("# one\n# two\n# three\n" + (repo / "b.py").read_text())
    rebuild(repo, lambda _message: None)
    # a method is found by the line it is defined on, so this fails when the lines are left behind
    assert [c["symbol"] for c in _impact(repo, "b.py:get")["callers"]["callers"]] == ["use"]


def test_carried_calls_to_or_from_code_that_is_gone_are_dropped(tmp_path):
    from aletheore.call_edges.store import stored_edges
    from aletheore.evidence import load_evidence

    repo = _call_repo(tmp_path)
    (repo / "b.py").write_text((repo / "b.py").read_text().replace("def old()", "def renamed()"))
    rebuild(repo, lambda _message: None)
    callees = {e["callee"] for e in stored_edges(load_evidence(repo)["repository"]["call_graph"])}
    assert "fb" in callees and "old" not in callees
    (repo / "a.py").unlink()
    rebuild(repo, lambda _message: None)
    assert stored_edges(load_evidence(repo)["repository"]["call_graph"]) == []


def test_a_full_scan_replaces_a_carried_call_graph(tmp_path):
    from aletheore.evidence import scan_repository

    repo = _call_repo(tmp_path)
    rebuild(repo, lambda _message: None)
    fresh = scan_repository(repo, check_vulnerabilities=False, check_licenses=False, check_static_analysis=False)
    assert "carried_from" not in fresh["repository"]["call_graph"]


def test_usages_tests_for_and_calls_say_the_calls_are_older(tmp_path):
    from aletheore.call_edges.query import find_calls
    from aletheore.evidence import load_evidence
    from aletheore.tests_for import tests_for_report
    from aletheore.usages import usages_report

    repo = _call_repo(tmp_path)
    (repo / "test_b.py").write_text("from b import fb\n\n\ndef test_fb():\n    assert fb() == 1\n")
    rebuild(repo, lambda _message: None)
    evidence = load_evidence(repo)
    note = "calls are from the full scan of"
    assert note in usages_report(evidence, repo, "fb")
    assert note in tests_for_report(evidence, repo, "b.py")
    assert note in find_calls(repo, "b.py", "fb", evidence)["note"]


def _module(*symbols):
    functions = [{"name": n, "start_line": s, "end_line": e} for n, s, e in symbols if n[0].islower()]
    classes = [{"name": n, "start_line": s, "end_line": e} for n, s, e in symbols if n[0].isupper()]
    return {"path": "a.py", "symbols": {"functions": functions, "classes": classes}}


def _section(*edges):
    return {"checked": True, "files": ["a.py"], "edges": [[0, a, line, 0, b, bl, 0] for a, line, b, bl in edges],
            "stats": {"by_language": {"python": {"edges": len(edges)}}}}


def test_carried_calls_do_not_move_onto_a_same_named_method_of_another_class():
    from aletheore.call_edges.store import carry_forward

    before = _module(("A", 1, 3), ("get", 2, 3), ("B", 4, 6), ("get", 5, 6), ("f", 7, 8))
    after = _module(("B", 1, 3), ("get", 2, 3), ("f", 4, 5))
    out = carry_forward(_section(("f", 8, "A.get", 2), ("f", 8, "B.get", 5)), None, [before], [after])
    assert [e[4] for e in out["edges"]] == ["B.get"]
    assert out["stats"]["by_language"]["python"]["edges"] == 1


def test_carried_call_follows_its_line_inside_an_edited_function(tmp_path):
    from aletheore.call_edges.store import carry_forward

    (tmp_path / "a.py").write_text("def fb():\n    pass\n\ndef fa():\n    pass\n    return fb()\n")
    before = _module(("fb", 1, 2), ("fa", 4, 5))
    after = _module(("fb", 1, 2), ("fa", 4, 6))
    out = carry_forward(_section(("fa", 5, "fb", 1)), None, [before], [after], tmp_path)
    assert [e[2] for e in out["edges"]] == [6]


def _git_files(repo, *names):
    from aletheore.scanner.detect import git_visible_paths

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("x = 1\n")
    git_visible_paths.cache_clear()


def test_a_source_folder_named_like_build_output_is_watched_as_the_scan_reads_it(tmp_path):
    from aletheore.watch import _watchable_top_level_dirs

    _git_files(tmp_path, "build/tasks.py", "pkg/release/notes.py", "dist/bundle.js", "src/out/gen.py", "app.py")
    (tmp_path / ".gitignore").write_text("/dist/\nsrc/out/\n")
    source, output = ["build/tasks.py", "pkg/release/notes.py"], ["dist/bundle.js", "src/out/gen.py"]
    assert [_is_relevant(tmp_path, tmp_path / f) for f in source] == [True, True]
    assert [_is_relevant(tmp_path, tmp_path / f) for f in output] == [False, False]
    assert {p.name for p in _current_mtimes(tmp_path)} == {"tasks.py", "notes.py", "app.py"}
    assert {p.name for p in _watchable_top_level_dirs(tmp_path)} == {"build", "pkg", "src"}


def test_without_git_a_build_folder_counts_as_source_only_inside_a_source_tree(tmp_path):
    for name in ("build/out.py", "src/pkg/build/step.py", "src/setup.py", "src/build/lib.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    found = {p.relative_to(tmp_path.resolve()).as_posix() for p in _current_mtimes(tmp_path)}
    assert found == {"src/pkg/build/step.py", "src/setup.py"}
    assert _is_relevant(tmp_path, tmp_path / "src/pkg/build/step.py")
    assert not _is_relevant(tmp_path, tmp_path / "src/build/lib.py")
    assert not _is_relevant(tmp_path, tmp_path / "build/out.py")


@pytest.mark.parametrize("name, relevant", [
    ("requirements.txt", True), ("backend/pyproject.toml", True), ("web/package.json", True), ("go.mod", True),
    ("App/App.csproj", True), ("node_modules/x/package.json", False), ("package-lock.json", True), ("notes.txt", False),
    ("requirements/base.txt", True), ("requirements-dev.txt", True), ("gradle/libs.versions.toml", True), ("uv.lock", True),
    ("dist/requirements.txt", False), ("docs/base.txt", False),
])
def test_an_edit_to_a_dependency_manifest_triggers_a_rescan(tmp_path, name, relevant):
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_text("x")
    assert _is_relevant(tmp_path, tmp_path / name) is relevant
    # in the baseline too: a rebuild reads the manifest, and on Linux that read alone is a file event
    assert ((tmp_path / name).resolve() in _current_mtimes(tmp_path)) is relevant


def test_an_ignored_file_beside_source_in_a_build_folder_is_not_watched(tmp_path):
    import subprocess

    from aletheore.scanner.detect import git_visible_paths
    from aletheore.watch import _current_mtimes, _is_relevant

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("/build/generated.py\n")
    (tmp_path / "build").mkdir()
    for name in ("tasks.py", "generated.py"):
        (tmp_path / "build" / name).write_text("x = 1\n")
    git_visible_paths.cache_clear()
    assert _is_relevant(tmp_path, tmp_path / "build" / "tasks.py")
    assert not _is_relevant(tmp_path, tmp_path / "build" / "generated.py")
    assert [p.name for p in _current_mtimes(tmp_path)] == ["tasks.py"]
    (tmp_path / "build" / "new.py").write_text("x = 1\n")  # made after the file list was read
    assert _is_relevant(tmp_path, tmp_path / "build" / "new.py")


def test_a_build_folder_made_while_watching_is_watched_unless_git_ignores_it(tmp_path):
    from aletheore.scanner.detect import git_visible_paths
    from aletheore.watch import _watchable_top_level_dirs

    _git_files(tmp_path, "app.py", "pkg/mod.py")
    (tmp_path / ".gitignore").write_text("/dist/\n/out/*\n!/out/keep.py\n")
    assert git_visible_paths(tmp_path.resolve()) is not None  # git's file list is read before the folders exist
    for name in ("build/tasks.py", "pkg/release/notes.py", "dist/bundle.js", "out/keep.py", "out/gen.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x = 1\n")
    assert {p.name for p in _watchable_top_level_dirs(tmp_path)} == {"build", "out", "pkg"}
    assert _is_relevant(tmp_path, tmp_path / "build/tasks.py")
    assert _is_relevant(tmp_path, tmp_path / "pkg/release/notes.py")
    assert _is_relevant(tmp_path, tmp_path / "out/keep.py")
    assert not _is_relevant(tmp_path, tmp_path / "out/gen.py")
    assert not _is_relevant(tmp_path, tmp_path / "dist/bundle.js")


def test_git_is_asked_once_about_an_ignored_output_folder(tmp_path):
    import aletheore.scanner.detect as detect

    _git_files(tmp_path, "app.py")
    (tmp_path / ".gitignore").write_text("dist/\n")
    (tmp_path / "web" / "dist").mkdir(parents=True)
    real, asked = subprocess.run, []
    assert detect.git_visible_paths(tmp_path.resolve()) is not None

    def counting(argv, *args, **kwargs):
        asked.append(argv)
        return real(argv, *args, **kwargs)

    with patch("subprocess.run", counting):
        for n in range(20):
            assert not _is_relevant(tmp_path, tmp_path / "web" / "dist" / f"chunk{n}.js")
    assert len(asked) == 1


def test_an_edit_to_gitignore_is_noticed_for_output_folders(tmp_path):
    from types import SimpleNamespace

    _git_files(tmp_path, "app.py")
    (tmp_path / ".gitignore").write_text("build/\n")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "tasks.py").write_text("x = 1\n")
    handler = _DebouncedHandler(tmp_path)
    assert not _is_relevant(tmp_path, tmp_path / "build" / "tasks.py")
    (tmp_path / ".gitignore").write_text("")
    handler.on_any_event(SimpleNamespace(is_directory=False, src_path=str(tmp_path / ".gitignore"), dest_path=None))
    assert _is_relevant(tmp_path, tmp_path / "build" / "tasks.py")


def test_files_already_in_a_new_folder_when_its_watch_starts_are_not_missed(tmp_path):
    handler = _DebouncedHandler(tmp_path)
    (tmp_path / "fresh" / "node_modules").mkdir(parents=True)
    handler.add_existing(tmp_path / "fresh")
    assert handler.take_settled_batch(0) is None
    (tmp_path / "fresh" / "a.py").write_text("x = 1\n")
    (tmp_path / "fresh" / "node_modules" / "b.js").write_text("x")
    handler.add_existing(tmp_path / "fresh")
    assert {p.name for p in handler.take_settled_batch(0)} == {"a.py"}


def _run_watch(repo, **kwargs):
    messages, stop = [], threading.Event()
    thread = threading.Thread(target=watch, args=(repo, messages.append),
                              kwargs={"debounce_seconds": 0.3, "stop": stop, **kwargs}, daemon=True)
    thread.start()
    time.sleep(1.0)
    return messages, stop, thread


def test_making_a_build_folder_with_source_rescans_by_itself(tmp_path):
    from aletheore.evidence import load_evidence

    repo = _git_repo(tmp_path)
    messages, stop, thread = _run_watch(repo)
    try:
        (repo / "build").mkdir()
        (repo / "build" / "tasks.py").write_text("def made():\n    return 1\n")
        assert _wait_for(lambda: "evidence updated" in messages, timeout=30), messages
        assert "build/tasks.py" in {m["path"] for m in load_evidence(repo)["repository"]["modules"]}
    finally:
        stop.set()
        thread.join(timeout=6)
