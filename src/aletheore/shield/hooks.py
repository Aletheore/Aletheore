"""Shield hook entry points: `python -m aletheore.shield.hooks <event>`.

Events, and what each one does:

- `pre-edit` (Claude Code PreToolUse, Edit|MultiEdit|Write): mark the session as one that edits, save the
  session's base evidence (once), checkpoint the working tree, prune old checkpoints (and base evidence copies
  older than 7 days) at most once an hour per session. Prints nothing.
- `post-edit` (PostToolUse, Edit|MultiEdit|Write): run the guard without registry lookups and, only when it has
  findings whose text differs from the last findings this session was given after an edit, hand them to the
  agent as `hookSpecificOutput.additionalContext` (the shape the hook-contract spike verified). The first edit of
  a session in a repository with tests also gets one line naming `aletheore baseline`: agents do not look for
  commands on their own, and otherwise call failures pre-existing unchecked or rebuild the comparison by hand.
- `turn-end` (Stop): in a session that edited, run the guard with registry lookups and show text that differs
  from the last turn-end text to the user as `systemMessage`. Never `decision: block`; silent when
  `stop_hook_active` is true.
- `session-end` (SessionEnd): write the session receipt (no registry lookups), delete the session's base
  evidence copy, prune old checkpoints, drop the hook state. Prints nothing, except one stderr line when the receipt
  could not be built.
- `pre-commit` (git pre-commit hook; no stdin; repo is the cwd or `--repo <path>`): print the guard text to
  stderr, one `aletheore shield: ` prefixed line each. Never blocks the commit.

Which repository: an edit belongs to the repository that contains the edited file (resolved from the nearest
existing folder of `tool_input.file_path`); the payload `cwd` is the fallback, and the only source for turn-end
and session-end. Shield acts on that repository only when it is the session's own (the same working tree as the
payload `cwd`) or when it turned Shield on itself (`<git dir>/aletheore-shield/setup/setup-record.json`, written by
`aletheore shield`), so a nested repository, submodule or worktree is checkpointed and guarded on its own only
after it opted in. An edit anywhere else gets no checkpoint, no base evidence, no hook state and no output.

Hook rules, as in `evidence_hook.py`: every event always returns 0, swallows every exception (a traceback goes
to stderr only when ALETHEORE_HOOK_DEBUG is set) and runs on a daemon worker thread joined with a hard stop.
The worker only computes; the caller's thread writes the output and only then records the state tied to it (the
dedupe hashes), so a worker that overruns its stop never prints and never marks text as said, and text a broken
pipe swallowed is said again next time. Heavy modules
are imported inside the handlers so the process starts fast.

Session ids: an id `state.session_state_path` rejects (missing, empty, or not a plain file-name token) is
treated as "" for checkpoints, the guard and the receipt (the receipt's "since the previous receipt" fallback
groups those checkpoints); its hook state is kept under the token `nosession`.

Hook state is a small JSON dict per session in `<git dir>/aletheore-shield/hook-<token>.json`, outside the
working tree, so it works in repositories that were never scanned and never creates `.aletheore/`. A corrupt
file reads as empty. Every read-modify-write takes one bounded OS lock for the folder (`.hook-state.lock`, see
`locking.file_lock`), re-reads the file, merges only the keys the writer owns and replaces it atomically, so
concurrent hooks never lose each other's keys; a lock still busy after its wait means the write is skipped and
pre-edit says the turn-end checks may be skipped. The hourly prune is claimed in one locked read-and-write, so
concurrent hooks prune once; it also removes other sessions' state files a week old (sessions that never reached
session end).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, NoReturn

from aletheore.shield import fsutil
from aletheore.shield.locking import file_lock

PRE_EDIT_STOP_S = 2.0
POST_EDIT_STOP_S = 2.0
TURN_END_STOP_S = 8.0
SESSION_END_STOP_S = 8.0
PRE_COMMIT_STOP_S = 8.0

POST_EDIT_BUDGET_S = 1.5
TURN_END_BUDGET_S = 6.0
SESSION_END_BUDGET_S = 6.0
PRE_COMMIT_BUDGET_S = 6.0

PRUNE_INTERVAL_S = 3600.0
# How long a hook waits for the state lock before giving up on its write. Each locked write takes tens of milliseconds
# on Windows (file creation and replace go through the virus scanner), so a dozen hooks queued behind one lock need
# well over the 0.25 s a bare lock allows; a hook that gives up loses its state silently. It stays under the 2 s hard
# stop of the pre- and post-edit hooks, which end the process whatever it is waiting on.
STATE_LOCK_WAIT_S = 1.0
HOOK_STATE_MAX_AGE_S = 7 * 24 * 3600.0
GUARD_MAX_LINES = 12
MAX_PAYLOAD_CHARS = 64 * 1024 * 1024
HEADER = "Aletheore Shield guard (working tree vs HEAD):"
PRE_COMMIT_PREFIX = "aletheore shield: "
STATE_DIRNAME = "aletheore-shield"
NO_SESSION_TOKEN = "nosession"  # nosec B105 - a state file name for payloads without a session id, not a secret
SETUP_DIRNAME = "setup"  # setup._SETUP_DIRNAME; not imported so the hooks stay light
SETUP_RECORD_NAME = "setup-record.json"  # setup.RECORD_NAME
# A post-edit guard runs without registry lookups by design, so saying so to the agent on every edit is noise.
_POST_EDIT_DROPPED_REASON = "registry lookups are off"
_GIT_PROBE_TIMEOUT_S = 2.0
BASELINE_HINT = (
    "To tell test failures this change caused from ones that were there before: aletheore baseline -- <test command>"
)
_HINT_PROBE_S = 0.3
_HINT_RESERVE_S = 0.5  # of the hook's hard stop, left for writing the answer
_EDIT_TOOLS = frozenset({"Edit", "MultiEdit", "Write"})

_now = time.time


def agent_output(event: str, text: str) -> dict | None:
    """The JSON a Claude Code hook prints for `text`: agent context after an edit, a user-only message at turn
    end, None for events whose output does not go through stdout JSON (or when there is nothing to say)."""
    if not text:
        return None
    body = f"{HEADER}\n{text}"
    if event == "post-edit":
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": body}}
    if event == "turn-end":
        return {"systemMessage": body}
    return None


# --------------------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------------------


def _debug(stderr, message: str | None = None) -> None:
    """Stderr is not part of the hook protocol, so it is safe to explain a silent hook there when asked to."""
    if not os.environ.get("ALETHEORE_HOOK_DEBUG"):
        return
    try:
        target = stderr or sys.stderr
        if message is None:
            import traceback

            traceback.print_exc(file=target)
        else:
            target.write(message + "\n")
    except Exception:  # noqa: BLE001 - a broken stderr must not break the hook either  # nosec B110
        pass


def _read_payload(stdin) -> dict | None:
    stream = stdin if stdin is not None else sys.stdin
    if stream is None:
        return None
    try:
        if stream.isatty():
            return None
    except (AttributeError, OSError, ValueError):
        pass
    if stdin is None and getattr(stream, "buffer", None) is not None:
        raw = stream.buffer.read(MAX_PAYLOAD_CHARS + 1)
    else:
        raw = stream.read(MAX_PAYLOAD_CHARS + 1)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not raw or len(raw) > MAX_PAYLOAD_CHARS:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _session_id(payload: dict) -> str:
    """The payload's session id when it is a plain file-name token (the rule state.session_state_path applies)."""
    from aletheore.shield import state

    value = payload.get("session_id")
    if isinstance(value, str) and state.session_state_path(Path("."), value) is not None:
        return value
    return ""


class _Repo(NamedTuple):
    top: Path
    git_dir: Path


def _resolve(start: Path) -> _Repo | None:
    """The working tree containing `start` (an existing folder) and its git dir, in one git call."""
    from aletheore.shield.gitutil import run_git

    try:
        if not start.is_dir():
            return None
    except OSError:
        return None
    result = run_git(start, "rev-parse", "--show-toplevel", "--absolute-git-dir", timeout=_GIT_PROBE_TIMEOUT_S)
    lines = result.stdout.decode("utf-8", "surrogateescape").splitlines()
    if result.returncode != 0 or len(lines) != 2 or not lines[0] or not lines[1]:
        return None
    return _Repo(Path(lines[0]), Path(lines[1]))


def _cwd_repo(payload: dict) -> _Repo | None:
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        return None
    return _resolve(Path(cwd))


def _edit_path(payload: dict) -> Path | None:
    """The absolute path the edit tool targets, or None when the payload is not a file edit."""
    tool = payload.get("tool_name")
    if tool is not None and tool not in _EDIT_TOOLS:
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path or "\0" in file_path:
        return None
    path = Path(file_path)
    if not path.is_absolute():
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            return None
        path = Path(cwd) / path
    return Path(os.path.abspath(path))


def _nearest_dir(path: Path) -> Path | None:
    """The closest existing folder holding `path` (the file itself may not exist yet)."""
    for candidate in path.parents:
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    return None


def _inside(path: Path, top: Path) -> bool:
    try:
        path.resolve().relative_to(top.resolve())
    except (ValueError, OSError):
        return False
    return True


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError):
        return False


def _opted_in(repo: _Repo) -> bool:
    """Whether `aletheore shield` set this repository up (its setup record exists in the git dir)."""
    try:
        return (repo.git_dir / STATE_DIRNAME / SETUP_DIRNAME / SETUP_RECORD_NAME).is_file()
    except OSError:
        return False


def _edit_repo(payload: dict) -> _Repo | None:
    """The repository the edited file belongs to, when Shield may act on it; None when the payload is no edit, the
    file is in no repository, or the repository is neither the session's own (the payload `cwd`'s) nor one that
    turned Shield on with `aletheore shield`. Checkpoints capture untracked files and live in refs a mirror push
    would publish, so a repository that never agreed to Shield gets nothing written to it."""
    path = _edit_path(payload)
    if path is None:
        return None
    folder = _nearest_dir(path)
    found = _resolve(folder) if folder is not None else None
    if found is not None and _inside(path, found.top) and _opted_in(found):
        return found
    cwd = payload.get("cwd")
    if found is not None and isinstance(cwd, str) and cwd and _same_dir(Path(cwd), found.top):
        session = found  # the session runs at this repository's top: no second probe needed
    else:
        session = _cwd_repo(payload)
    if found is None or not _inside(path, found.top):
        found = session
    if found is None or session is None or not _inside(path, found.top) or not _same_dir(found.top, session.top):
        return None
    return found


# --------------------------------------------------------------------------------------------------
# Hook state (in the git dir)
# --------------------------------------------------------------------------------------------------


def _state_path(repo: _Repo, session_id: str) -> Path:
    return repo.git_dir / STATE_DIRNAME / f"hook-{session_id or NO_SESSION_TOKEN}.json"


def _load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _state_lock(path: Path):
    """The one bounded OS lock (see locking.file_lock) every read-modify-write of the hook state folder takes."""
    return file_lock(path.parent / ".hook-state.lock", timeout=STATE_LOCK_WAIT_S)


def _merge_into(path: Path, updates: dict) -> bool:
    """Merge `updates` into the newest copy of the file and replace it atomically; the caller holds the state lock.
    False (with a debug note) when it could not be written."""
    from aletheore.shield.fsutil import atomic_write_text

    try:
        data = _load_state(path)
        data.update(updates)
        # Private (0600) like the rest of the git dir's state; its own leftovers go with the week-old prune.
        atomic_write_text(path, json.dumps(data, sort_keys=True), mode=0o600, cleanup=False)
        return True
    except OSError:
        _debug(None, "Shield hook state could not be saved")
        return False


def _update_state(path: Path, updates: dict) -> bool:
    """Merge `updates` into the state file under the state lock, so two hooks writing different keys at once both
    land. False, with a debug note, when the lock stayed busy for its bounded wait or the write failed."""
    try:
        path.parent.mkdir(exist_ok=True)  # inside the git dir, which exists; never creates anything else
        with _state_lock(path) as acquired:
            if not acquired:
                _debug(None, "Shield hook state was not saved: state lock is busy")
                return False
            return _merge_into(path, updates)
    except OSError:
        _debug(None, "Shield hook state could not be saved")
        return False


def _claim_prune(path: Path) -> float | None:
    """The time of this hook's hourly prune, or None when it is not due: of concurrent hooks exactly one claims it,
    recording the time in the same locked step that read the last one. A busy lock means another hook is in there."""
    try:
        path.parent.mkdir(exist_ok=True)  # like _update_state: inside the git dir, never creates anything else
        with _state_lock(path) as acquired:
            if not acquired:
                return None
            now = _now()  # read after the wait: a time from before it could look older than the claim it waited on
            last = _load_state(path).get("last_prune")
            if isinstance(last, (int, float)) and 0 <= now - last < PRUNE_INTERVAL_S:
                return None
            return now if _merge_into(path, {"last_prune": now}) else None
    except OSError:
        _debug(None, "Shield prune could not be claimed")
        return None


def _prune_hook_state(path: Path, now: float) -> None:
    """Remove other sessions' state files (and temporary files killed writers left) after seven inactive days,
    serialized with state writers. Sessions that never reached session end leave theirs behind."""
    try:
        with _state_lock(path) as acquired:
            if not acquired:
                _debug(None, "Shield stale hook state was not pruned: state lock is busy")
                return
            for old in path.parent.iterdir():
                name = old.name
                if not (name.startswith("hook-") and name.endswith(".json")) and not (
                        name.startswith(".hook-") and name.endswith(".tmp")):
                    continue
                try:
                    if old != path and not old.is_symlink() and now - old.stat().st_mtime > HOOK_STATE_MAX_AGE_S:
                        old.unlink()
                except OSError:
                    continue
    except OSError:
        _debug(None, "Shield stale hook state could not be pruned")


def _sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------------------------------
# Events. Each returns an Output for the caller's thread to record and write, or None for silence.
# --------------------------------------------------------------------------------------------------


class Said(NamedTuple):
    """A dedupe record: `digest` under `key` in the state `path`, written once the output is known to be delivered.
    The caller's thread checks it again and writes it under the state lock (see `_deliver`)."""

    path: Path
    key: str
    digest: str


class Output(NamedTuple):
    stdout: str = ""
    stderr: str = ""
    # State to record once the output is known to be emitted: a Said (the dedupe hashes) or any other callable.
    commit: "Said | Callable[[], None] | None" = None


def _pre_edit(payload: dict | None) -> Output | None:
    if payload is None:
        return None
    repo = _edit_repo(payload)
    if repo is None:
        return None
    session_id = _session_id(payload)
    path = _state_path(repo, session_id)
    # Written first, before any git work and before the repo-state gate: the session did edit this repository,
    # so turn-end (the only in-session guard with registry lookups) must run even in a detached-HEAD, merge or
    # rebase state where checkpoints are not taken, or when the checkpoint is cut off by the hard stop.
    state_saved = _update_state(path, {"edited": True})
    warning = None if state_saved else Output(stderr=PRE_COMMIT_PREFIX +
        "session state could not be saved; turn-end checks may be skipped.\n")
    from aletheore.shield import checkpoint, guard_evidence
    from aletheore.shield.gitutil import repo_state

    checked = repo_state(repo.top)
    if not checked.ok:
        return warning  # only checkpoint/prune/base-evidence work requires a supported repository state
    pruned_at = _claim_prune(path)  # claimed before pruning, so a parallel call skips it
    if session_id:
        guard_evidence.save_base_evidence(repo.top, session_id)  # idempotent: keeps the first copy
    checkpoint.take_checkpoint(repo.top, session_id, checked=checked)
    if pruned_at is not None:
        checkpoint.prune_checkpoints(repo.top)
        guard_evidence.prune_base_evidence(repo.top)  # copies left by sessions that never reached session end
        _prune_hook_state(path, pruned_at)
    return warning


def _guard_report(repo: _Repo, session_id: str, *, budget_s: float, lookups: bool | None, settled: bool = True):
    from aletheore.shield import guard, guard_evidence

    base = guard_evidence.load_base_evidence(repo.top, session_id) if session_id else None
    return guard.run_guard(repo.top, budget_s=budget_s, base_evidence=base, lookups=lookups, settled=settled)


def _dedupe(path: Path, key: str, digest: str) -> Said | None:
    """What to record for `digest` under `key`, or None when it is already recorded. The caller's thread checks again
    under the state lock right before writing, since a concurrent hook may have said it meanwhile."""
    if _load_state(path).get(key) == digest:
        return None
    return Said(path, key, digest)


def _has_tests(repo: _Repo, timeout: float) -> bool | None:
    """None when git did not answer in time."""
    from aletheore.shield.gitutil import run_git

    # Folder and file names only: loading the full test-path rules would cost this hook more than the hint is worth.
    listed = run_git(
        repo.top, "ls-files", "-z", "--", ":(icase,glob)**/*test*", ":(icase,glob)**/*test*/**", ":(icase,glob)**/*_spec.rb",
        ":(glob)**/*.spec.*", timeout=timeout,
    )  # fmt: skip
    return bool(listed.stdout) if listed.returncode == 0 else None


def _baseline_hint(repo: _Repo, path: Path, started: float) -> Output | None:
    """The pointer to `aletheore baseline`, once per session, with its own dedupe record. Only for an edit that has
    nothing else to say, and only in time the guard left over: it must never cost a finding."""
    said = _dedupe(path, "baseline_hint", "done")
    left = POST_EDIT_STOP_S - _HINT_RESERVE_S - (time.monotonic() - started)
    if said is None or left <= 0:
        return None
    has_tests = _has_tests(repo, min(_HINT_PROBE_S, left))
    if has_tests is None:
        return None  # the next edit asks again
    if not has_tests:
        return Output(commit=said)
    output = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": BASELINE_HINT}}
    return Output(json.dumps(output), "", said)


def _post_edit(payload: dict | None) -> Output | None:
    started = time.monotonic()
    if payload is None:
        return None
    repo = _edit_repo(payload)
    if repo is None:
        return None
    from aletheore.shield.guard import GuardReport, render_report

    session_id = _session_id(payload)
    state_path = _state_path(repo, session_id)
    # Registry lookups never run per edit (spec budgets): they belong to turn-end and pre-commit.
    report = _guard_report(repo, session_id, budget_s=POST_EDIT_BUDGET_S, lookups=False, settled=False)
    findings = render_report(GuardReport(report.findings, ()), max_lines=GUARD_MAX_LINES)
    # The hash covers the findings only: "not checked" reasons vary with timing and evidence age, and a change
    # in them alone is not worth interrupting the agent for.
    said = _dedupe(state_path, "last_edit_sha", _sha(findings) if findings else "")
    if not findings and not _load_state(state_path).get("last_edit_sha"):
        said = None  # nothing was said before either, so there is nothing to record
    if said is None:
        return _baseline_hint(repo, state_path, started)
    if not findings:
        return Output(commit=said)
    reasons = tuple(r for r in report.not_checked if not r.startswith(_POST_EDIT_DROPPED_REASON))
    text = render_report(GuardReport(report.findings, reasons), max_lines=GUARD_MAX_LINES)
    return Output(json.dumps(agent_output("post-edit", text)), "", said)


def _turn_end(payload: dict | None) -> Output | None:
    if payload is None or payload.get("stop_hook_active") is True:
        return None
    repo = _cwd_repo(payload)
    if repo is None:
        return None
    session_id = _session_id(payload)
    path = _state_path(repo, session_id)
    if not _load_state(path).get("edited"):
        return None  # a session that only read files gets no guard report
    from aletheore.shield.guard import render_report

    report = _guard_report(repo, session_id, budget_s=TURN_END_BUDGET_S, lookups=None)
    text = render_report(report, max_lines=GUARD_MAX_LINES)
    said = _dedupe(path, "last_turn_sha", _sha(text) if text else "")
    if not text or said is None:
        return Output(commit=said)
    return Output(json.dumps(agent_output("turn-end", text)), "", said)


def _session_end(payload: dict | None) -> Output | None:
    if payload is None:
        return None
    repo = _cwd_repo(payload)
    if repo is None:
        return None
    from aletheore.shield import checkpoint, guard_evidence, receipt

    session_id = _session_id(payload)
    failure = ""
    try:
        # lookups=False: session end never waits on the network; registry lookups belong to turn end, commit and
        # `aletheore shield check`.
        built = receipt.build_receipt(repo.top, session_id, budget_s=SESSION_END_BUDGET_S, lookups=False)
        if built is not None:
            failed = [n for n in built.report.not_checked if n.startswith(receipt.FAILED_NOTE)]
            if failed and not built.files:
                # SessionEnd has no stdout channel; stderr reaches the user's hook log (and stays out of the protocol).
                failure = f"{PRE_COMMIT_PREFIX}{failed[0]}\n"
            receipt.write_receipt(repo.top, built)
    finally:
        # The session's copy of the evidence is only needed until its receipt is written, even a failed one.
        if session_id:
            guard_evidence.delete_base_evidence(repo.top, session_id)
    # Bounded refs even where no editing session ever reached its hourly prune.
    checkpoint.prune_checkpoints(repo.top)
    if session_id:
        try:
            _state_path(repo, session_id).unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            _debug(None, f"aletheore shield: could not remove the hook state: {type(error).__name__}: {error}")
    return Output("", failure) if failure else None


def _pre_commit(args: list[str]) -> Output | None:
    start = Path.cwd()
    for position, arg in enumerate(args):
        if arg == "--repo" and position + 1 < len(args):
            start = Path(args[position + 1])
        elif arg.startswith("--repo="):
            start = Path(arg.split("=", 1)[1])
    repo = _resolve(start)
    if repo is None:
        return None
    from aletheore.shield import guard

    report = guard.run_guard(repo.top, budget_s=PRE_COMMIT_BUDGET_S)
    text = guard.render_report(report, max_lines=GUARD_MAX_LINES)
    if not text:
        return None
    return Output("", "".join(f"{PRE_COMMIT_PREFIX}{line}\n" for line in text.splitlines()))


_STOPS = {
    "pre-edit": "PRE_EDIT_STOP_S",
    "post-edit": "POST_EDIT_STOP_S",
    "turn-end": "TURN_END_STOP_S",
    "session-end": "SESSION_END_STOP_S",
    "pre-commit": "PRE_COMMIT_STOP_S",
}
_HANDLERS = {"pre-edit": _pre_edit, "post-edit": _post_edit, "turn-end": _turn_end, "session-end": _session_end}

# Set when a worker was abandoned at its hard stop (run_and_exit then exits without interpreter shutdown, which
# could wait on a thread holding the import lock).
abandoned = False


def _work(event: str, args: list[str], stdin) -> Output | None:
    if event == "pre-commit":
        return _pre_commit(args)  # git gives the hook no payload; stdin is never read
    return _HANDLERS[event](_read_payload(stdin))


def _write(stream, text: str) -> bool:
    """Write and flush; False when the stream refused (a closed or broken pipe must not change the outcome)."""
    try:
        stream.write(text)
        stream.flush()
    except Exception:  # noqa: BLE001
        _debug(None, "Shield hook output could not be written")
        return False
    return True


def _deliver(output: Output, stdout, stderr) -> None:
    """Write the output, and record its state only when every write succeeded, so text a broken pipe swallowed is
    said again next time. A dedupe record (Said) is checked again and written under the state lock: of two hooks
    with the same text at once only one says it.

    Writing inside the lock is what makes that exactly once (write first, record after, and two hooks both say it).
    The hold is bounded for everyone else: the text is a few lines, far below a pipe's buffer, and every other taker
    of the lock waits at most file_lock's 0.25 s and then goes on without it (a state write is skipped and said
    again later, never blocked), so a stalled reader of this hook's stdout cannot hang other hooks."""
    commit = output.commit
    if not isinstance(commit, Said):
        delivered = _write(stdout, output.stdout) if output.stdout else True
        if output.stderr:
            delivered = _write(stderr, output.stderr) and delivered
        if delivered and commit is not None:
            commit()
        return
    try:
        commit.path.parent.mkdir(exist_ok=True)
        with _state_lock(commit.path) as acquired:
            if acquired and _load_state(commit.path).get(commit.key) == commit.digest:
                return  # a concurrent hook said it already
            delivered = _write(stdout, output.stdout) if output.stdout else True
            if output.stderr:
                delivered = _write(stderr, output.stderr) and delivered
            if delivered and acquired:
                _merge_into(commit.path, {commit.key: commit.digest})
    except OSError:
        _debug(None, "Shield hook output state could not be recorded")


def main(argv: list[str] | None = None, stdin=None, stdout=None, stderr=None) -> int:
    """Run one hook event. Always returns 0; prints only the event's own output, and nothing on any error."""
    global abandoned
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        event = args[0] if args else ""
        if event not in _STOPS:
            return 0
        result: list = []

        def worker() -> None:
            try:
                result.append(_work(event, args[1:], stdin))
            except BaseException:  # a hook must never break the agent; keep the reason for debugging
                _debug(stderr)

        stop = globals()[_STOPS[event]]
        fsutil.set_hook_deadline(time.monotonic() + stop)  # lock waits and replace retries must end before the hard stop
        thread = threading.Thread(target=worker, name=f"aletheore-shield-{event}", daemon=True)
        thread.start()
        thread.join(stop)
        # The worker never records output state itself, so taking `result` here (or not) is the only decision;
        # an answer that lands after this check is dropped whole.
        if not result:
            abandoned = thread.is_alive()
            if abandoned:
                _debug(stderr, f"aletheore shield: {event} stopped at its {stop:g} s limit")
            return 0
        output = result[0]
        if output is None:
            return 0
        _deliver(output, stdout or sys.stdout, stderr or sys.stderr)
    except BaseException:
        _debug(stderr)
    finally:
        # The deadline is this run's. Left set, it cuts every later lock wait and replace retry in the same process
        # to nothing once it has passed, so writers that find a lock busy skip their write (#1428).
        fsutil.set_hook_deadline(None)
    return 0


def run_and_exit(argv: list[str] | None = None) -> NoReturn:
    """Process entry point: run `main`, flush, and leave with exit code 0 straight away.

    `os._exit` skips interpreter shutdown, which could otherwise wait on a worker abandoned at its hard stop or
    fail flushing a closed stdout (turning exit 0 into exit 120)."""
    code = 0
    try:
        code = main(argv)
    finally:
        for stream in (sys.stdout, sys.stderr):
            try:
                if stream is not None:
                    stream.flush()
            except Exception:  # noqa: BLE001  # nosec B110 - a closed stream at exit has nowhere to report to
                pass
        os._exit(code)


if __name__ == "__main__":
    run_and_exit()
