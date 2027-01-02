"""Claude Code PreToolUse/PostToolUse hooks for `Read`: skip re-reading a file whose content on
disk hasn't changed since the agent already read it in full earlier in the same session.

Motivation (measured, not assumed): a waste audit of 59 real Claude Code sessions found 34% of
all Read calls were re-reads of a file unchanged since the agent's own last read of it - the
single largest concrete waste pattern found that wasn't already explained by something else.

Opt-in (ALETHEORE_READ_GUARD=1) until benchmarked, same convention as task_locator's prompt-context
hook. Only ever acts on a *full* read (no offset/limit in tool_input) - a partial read is a
different request and is never blocked or recorded, so it can't collide with full-read tracking.

Deliberately conservative about what the deny reason claims: there is no reliable signal in the
PreToolUse payload for whether the agent's context has since been compacted, so the message never
asserts the file's contents are still in the agent's context - only that the file is unchanged on
disk since a recorded earlier read this session, leaving the decision (reuse, re-check with a
scoped read, or re-read anyway) to the agent. This is a soft deny with an escape valve, not a hard
block: the agent can always issue a scoped read (with offset/limit) to see the file again, since
scoped reads are never denied.

State lives in the scanned repo's own `.aletheore/` directory (same precedent as file_cache.py:
never create that directory standalone, only use it if a scan already created one), one JSON file
per session so concurrent sessions never contend on the same file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)

READ_GUARD_ENV_VAR = "ALETHEORE_READ_GUARD"
_STATE_DIRNAME = "read_guard"


def _state_path(repo_path: Path, session_id: str) -> Path | None:
    """None when there's nowhere safe to keep state (no `.aletheore/` dir, or a bad session id)."""
    if not session_id or "/" in session_id or "\\" in session_id or "\0" in session_id or session_id in (".", ".."):
        return None
    try:
        if not (repo_path / ".aletheore").is_dir():
            return None
    except OSError:
        return None
    return repo_path / ".aletheore" / _STATE_DIRNAME / f"{session_id}.json"


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(path: Path, state: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


# A Read with no offset/limit returns at most this many lines, and cuts a longer line at this
# many characters, so a bigger file was only partly shown by it.
_READ_TOOL_MAX_LINES = 2000
_READ_TOOL_MAX_LINE_CHARS = 2000
# 2,000 lines of up to 2,000 characters (4 bytes each at most) is 16 MB; any file beyond it cannot be shown whole.
_MAX_TRACKED_BYTES = _READ_TOOL_MAX_LINES * _READ_TOOL_MAX_LINE_CHARS * 4


def _fits_in_one_read(data: bytes) -> bool:
    """True when a single whole-file Read returns all of `data` (see the limits above)."""
    lines = data.split(b"\n")
    if len(lines) > _READ_TOOL_MAX_LINES + (1 if data.endswith(b"\n") else 0):
        return False
    return all(len(line) <= _READ_TOOL_MAX_LINE_CHARS for line in lines)


def _file_digest(path: Path) -> tuple[str, int] | None:
    """(sha256 hex, size) of the file's current bytes on disk, or None if it can't be read or if
    one whole-file Read would not have shown all of it. Without the second check a file over the
    Read limits would be recorded as read in full after its head was shown, and a later read of
    the rest would be denied with a reason that says the whole file was already seen."""
    try:
        # One whole-file Read shows at most 2,000 lines of 2,000 characters, so nothing bigger can ever be recorded:
        # stat first, rather than read a multi-gigabyte log into memory on every Read to find that out.
        if path.stat().st_size > _MAX_TRACKED_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if not _fits_in_one_read(data):
        return None
    return hashlib.sha256(data).hexdigest(), len(data)


def _is_full_read(tool_input: dict[str, Any]) -> bool:
    """Only a plain, whole-file Read is tracked; a ranged one (offset/limit) is a different
    request and must never be matched against - or allowed to overwrite - full-read state."""
    return "offset" not in tool_input and "limit" not in tool_input


def _resolve_target(cwd: str, file_path: str) -> tuple[Path, str]:
    raw = Path(file_path)
    target = raw if raw.is_absolute() else Path(cwd) / raw
    return target, os.path.realpath(target)


def _pre_read_decision(payload: dict[str, Any], *, record_meter_event: bool = False) -> dict[str, Any] | None:
    """Build the hook decision; meter only when called from the enabled hook entry point."""
    tool_input = payload.get("tool_input")
    session_id = payload.get("session_id")
    cwd = payload.get("cwd")
    if not isinstance(tool_input, dict) or not isinstance(session_id, str) or not isinstance(cwd, str):
        return None
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path or not _is_full_read(tool_input):
        return None

    state_path = _state_path(Path(cwd), session_id)
    if state_path is None:
        return None
    target, state_key = _resolve_target(cwd, file_path)
    state = _load_state(state_path)
    record = state.get(state_key)
    if not isinstance(record, dict):
        record = state.get(file_path)
    if not isinstance(record, dict):
        return None

    digest = _file_digest(target)
    if digest is None:
        return None
    current_hash, current_size = digest
    if record.get("sha256") != current_hash or record.get("size") != current_size:
        return None

    decision = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"{file_path} was already read in full earlier this session and is byte-for-byte "
                "unchanged on disk since. If you still have its contents from that earlier read, "
                "use that instead of re-reading. If you only need to confirm or re-check a specific "
                "part, a targeted grep or a Read with offset/limit will cost far less than a full "
                "re-read and is not blocked by this guard. Re-read in full only if you have reason "
                "to believe your earlier view of it is no longer reliable."
            ),
        }
    }
    if record_meter_event:
        try:
            from aletheore.token_meter import record_read_guard

            record_read_guard(Path(cwd), current_size)
        except Exception:
            # Meter state must never change the allow/deny decision or fail a hook.
            _LOG.debug("token meter event recording failed", exc_info=True)
    return decision


def pre_read_decision(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Compute a decision without recording meter events.

    Hook entry points use main_pre, which records actual emitted denials. Keeping
    this evaluator free of metering avoids counting previews or repeated checks.
    """
    return _pre_read_decision(payload)



def record_read(payload: dict[str, Any]) -> None:
    """What a PostToolUse hook on Read should do: record the file's current on-disk hash so a
    later identical full read can be recognized as redundant. Deliberately ignores the tool's own
    response payload (its exact shape is a moving target) and re-stats the file itself instead -
    the fact worth recording is "unchanged since the agent last saw it", which only the file's own
    bytes can answer accurately."""
    tool_input = payload.get("tool_input")
    session_id = payload.get("session_id")
    cwd = payload.get("cwd")
    if not isinstance(tool_input, dict) or not isinstance(session_id, str) or not isinstance(cwd, str):
        return
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path or not _is_full_read(tool_input):
        return

    state_path = _state_path(Path(cwd), session_id)
    if state_path is None:
        return
    target, state_key = _resolve_target(cwd, file_path)
    digest = _file_digest(target)
    if digest is None:
        return
    current_hash, current_size = digest

    state = _load_state(state_path)
    state[state_key] = {"sha256": current_hash, "size": current_size}
    _save_state(state_path, state)


def main_pre(stdin=None, stdout=None, environ=None) -> int:
    """Entry point for `aletheore hook pre-read`. Always exits 0; prints nothing unless denying."""
    import sys

    env = os.environ if environ is None else environ
    try:
        if not env.get(READ_GUARD_ENV_VAR):
            return 0
        payload = json.loads((stdin or sys.stdin).read() or "{}")
        if not isinstance(payload, dict):
            return 0
        out = _pre_read_decision(payload, record_meter_event=True)
        if out:
            (stdout or sys.stdout).write(json.dumps(out))
    except Exception:  # a hook must never block the agent; keep the reason for debugging
        _LOG.debug("read guard hook failed; allowing the call", exc_info=True)
    return 0


def main_post(stdin=None, stdout=None, environ=None) -> int:
    """Entry point for `aletheore hook post-read`. Always exits 0 and prints nothing - it only
    records state for the next PreToolUse call to use."""
    import sys

    env = os.environ if environ is None else environ
    try:
        if not env.get(READ_GUARD_ENV_VAR):
            return 0
        payload = json.loads((stdin or sys.stdin).read() or "{}")
        if isinstance(payload, dict):
            record_read(payload)
    except Exception:  # a hook must never block the agent; keep the reason for debugging
        _LOG.debug("read guard hook failed; allowing the call", exc_info=True)
    return 0


def _module_main() -> int:
    """Entry point used by the consent-installed Claude Code hooks."""
    import argparse

    parser = argparse.ArgumentParser(description="Aletheore's optional local unchanged-read guard hook")
    parser.add_argument("event", choices=("pre", "post"))
    # Ownership marker used by the installer to identify its exact hook entries,
    # not an authentication token. Running this module is explicit opt-in itself.
    parser.add_argument("--setup-id", help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.environ[READ_GUARD_ENV_VAR] = "1"
    return main_pre() if args.event == "pre" else main_post()


if __name__ == "__main__":
    raise SystemExit(_module_main())
