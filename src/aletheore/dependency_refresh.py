"""Check the dependencies again after a manifest or lock file edit in a watch session.

A watch rebuild skips the vulnerability and license checks, which use the network, and keeps the last full scan's answer.
That answer is wrong once a dependency changes: a fixed version stayed reported and a newly added package was never checked.
The checks are cheap to repeat, because the versions already looked up are cached."""
from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

STALE_NOTE = "dependency files changed after this check, and the versions they name now have not been checked"
# evidence section -> its name in `disabled_checks`
_CHECKS = {"dependency_vulnerabilities": "vulnerabilities", "dependency_licenses": "licenses"}


def _still_pinned(section: dict, repo_path: Path) -> dict:
    """The old answer without the findings for versions no manifest names any more, marked as out of date."""
    from aletheore.vulnerabilities import collect_pins

    findings = section["findings"]
    try:
        pins, _, info = collect_pins(repo_path)
    except OSError:
        pass
    else:
        if not info["unreadable_manifest_dirs"] and not info["manifest_dirs_truncated"]:
            named = set(pins)
            findings = [f for f in findings if (f.get("package"), f.get("installed_version"), f.get("ecosystem")) in named]
    note = section.get("note")
    if not note:
        note = STALE_NOTE
    elif STALE_NOTE not in note:
        note = f"{note}; {STALE_NOTE}"
    return {**section, "findings": findings, "note": note}


def refresh_dependency_checks(
    repo_path: Path, *, allow_network: bool = True, edit_gitignore: bool = True, superseded: Callable[[], bool] = lambda: False
) -> bool:
    """Run again the checks the last scan ran, and store the answers. False when one could not be completed.

    A check the last scan skipped, or .aletheore.json turns off, stays off. The network calls run without
    EVIDENCE_WRITE_LOCK, so rebuilds and scans go on meanwhile; an answer that `superseded` calls out of date is dropped."""
    from aletheore import licenses, vulnerabilities
    from aletheore.evidence import load_evidence, write_evidence
    from aletheore.repo_config import load_repo_config
    from aletheore.watch import EVIDENCE_WRITE_LOCK

    disabled = load_repo_config(repo_path)["disabled_checks"]
    security = load_evidence(repo_path)["security"]
    wanted = [
        name
        for name, check in _CHECKS.items()
        if isinstance(security.get(name), dict) and security[name].get("checked") and check not in disabled
    ]
    if not wanted:
        return True
    run = {"dependency_vulnerabilities": vulnerabilities.check_vulnerabilities,
           "dependency_licenses": licenses.check_dependency_licenses}
    answers = {name: run[name](repo_path) for name in wanted} if allow_network else {}
    with EVIDENCE_WRITE_LOCK:
        if superseded():
            return True
        evidence = load_evidence(repo_path)
        for name in wanted:
            answer = answers.get(name) or {}
            evidence["security"][name] = answer if answer.get("checked") else _still_pinned(evidence["security"][name], repo_path)
        write_evidence(evidence, repo_path, edit_gitignore=edit_gitignore)
    return all(name in answers and answers[name].get("checked") for name in wanted)


class DependencyRefresher:
    """Runs the checks on a thread of their own, one at a time: a new lock file can mean hundreds of lookups, and edits
    should go on being picked up meanwhile. A request made during a run starts another when it ends."""

    def __init__(self, repo_path: Path, report: Callable[[str], None], stop: threading.Event, allow_network: bool = True) -> None:
        self._repo_path = repo_path
        self._report = report
        self._stop = stop
        self._allow_network = allow_network
        self._lock = threading.Lock()
        self._again = False
        self._thread: threading.Thread | None = None
        # The last run could not reach an answer: the watch loop asks again after its next rebuild.
        self.needs_retry = False

    def request(self) -> None:
        with self._lock:
            self._again = True
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="aletheore-dependency-checks", daemon=True)
                self._thread.start()

    def join(self, timeout: float) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _superseded(self) -> bool:
        return self._again or self._stop.is_set()

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._again or self._stop.is_set():
                    self._thread = None
                    return
                self._again = False
            try:
                done = refresh_dependency_checks(
                    self._repo_path, allow_network=self._allow_network, superseded=self._superseded)
                message = "dependency checks updated" if done else (
                    "dependency checks could not be completed; trying again after the next edit" if self._allow_network
                    else "dependencies changed; not checked, because network access is not permitted")
            except Exception as exc:  # noqa: BLE001 - must not end the watch
                done, message = False, f"dependency checks failed ({type(exc).__name__}: {exc})"
            # Without network access another try would end the same way.
            self.needs_retry = not done and self._allow_network
            if not self._superseded():
                self._report(message)
