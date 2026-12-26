"""Bridges the local-only custom-skill storage in skill_hub.py to the
server's `/v1/custom-skills` endpoints: a best-effort push whenever a skill
is added locally, and a pull-merge run once at login.

Design note - do not use filesystem mtime for merge decisions. An earlier
draft compared the local file's mtime against the server's `updated_at`.
That breaks under a `git checkout`, a backup restore, or a plain file copy -
all of which change mtime without the content actually changing, and would
cause this module to silently push stale content over a newer server copy
(or the reverse). Instead, this module maintains its own small sidecar
state file (`.sync_state.json`, alongside the custom skill files) recording,
per skill name, the content hash and the server's `updated_at` *as of the
last successful sync*. Comparing against that sidecar, not the filesystem,
is what makes "has this changed since we last synced it" accurate
regardless of what touched the file's mtime.
"""

import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from aletheore import credentials, skill_hub

logger = logging.getLogger(__name__)

_PRODUCTION_API_BASE_URL = "https://app.aletheore.com"
API_URL_ENV = "ALETHEORE_API_URL"


def _api_base_url() -> str:
    """The Aletheore account API used by login and Hallbook sync. Production unless ALETHEORE_API_URL points at a
    staging or local server you run yourself (for testing sign-in and sync end to end)."""
    return (os.environ.get(API_URL_ENV) or _PRODUCTION_API_BASE_URL).rstrip("/")


DEFAULT_API_BASE_URL = _PRODUCTION_API_BASE_URL  # kept for importers; call _api_base_url() for the live value
_SYNC_STATE_FILENAME = ".sync_state.json"
_PENDING_DELETES_FILENAME = ".pending_deletes.json"
_SYNC_ACCOUNT_FILENAME = ".sync_account"


def _personal_token() -> str | None:
    if not credentials.has_api_key(
        "ALETHEORE_PERSONAL_TOKEN",
        "aletheore-personal",
        credentials_path=credentials.DEFAULT_CREDENTIALS_PATH,
    ):
        return None
    return credentials.get_api_key(
        "ALETHEORE_PERSONAL_TOKEN",
        "aletheore-personal",
        credentials_path=credentials.DEFAULT_CREDENTIALS_PATH,
        prompt_fn=lambda _msg: "",
    )


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def _sync_state_path() -> Path:
    return skill_hub.custom_skills_dir() / _SYNC_STATE_FILENAME


def _load_sync_state() -> dict:
    """Bookkeeping, not data a user can lose anything real from - a
    missing or corrupt sidecar file just means every skill is treated as
    never-synced-from-this-machine on the next merge, never a crash."""
    path = _sync_state_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _save_sync_state(state: dict) -> None:
    path = _sync_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _record_sync_state(name: str, synced_at, content_hash: str) -> None:
    state = _load_sync_state()
    state[name] = {"synced_at": synced_at, "content_hash": content_hash}
    _save_sync_state(state)


def _pending_deletes_path() -> Path:
    return skill_hub.custom_skills_dir() / _PENDING_DELETES_FILENAME


def _load_pending_deletes() -> set[str]:
    """Bookkeeping, not data a user can lose anything real from - a
    missing or corrupt tombstone file just means nothing is currently
    suppressed from re-pull, never a crash. Mirrors `_load_sync_state`'s
    tolerate-anything pattern exactly."""
    path = _pending_deletes_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return set()
    try:
        loaded = json.loads(raw)
    except ValueError:
        return set()
    return set(loaded) if isinstance(loaded, list) else set()


def _save_pending_deletes(names: set[str]) -> None:
    path = _pending_deletes_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(names), indent=2), encoding="utf-8")


def _record_pending_delete(name: str) -> None:
    names = _load_pending_deletes()
    names.add(name)
    _save_pending_deletes(names)


def _clear_pending_delete(name: str) -> None:
    names = _load_pending_deletes()
    if name not in names:
        return
    names.discard(name)
    _save_pending_deletes(names)


def _parse_timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _is_newer(candidate, baseline) -> bool:
    """Whether `candidate` (a server `updated_at`) is strictly newer than
    `baseline` (a stored `synced_at`). Both values originate from the same
    server field, so they share its format; falls back to a plain string
    comparison (still correct for ISO-8601 strings in the same format and
    timezone) only if either value can't be parsed as a timestamp."""
    parsed_candidate = _parse_timestamp(candidate)
    parsed_baseline = _parse_timestamp(baseline)
    if parsed_candidate is not None and parsed_baseline is not None:
        return parsed_candidate > parsed_baseline
    return str(candidate) > str(baseline)


# What a best-effort push or delete came to. The callers turn it into one line for the user with push_note and
# delete_note; the details of a failure (never the token) go to the debug log.
SYNCED = "synced"
LOGGED_OUT = "logged_out"
OFFLINE = "offline"
UNAUTHORIZED = "unauthorized"
SERVER_ERROR = "server_error"
NOTHING_TO_DO = "nothing_to_do"  # delete while logged out of a skill that was never synced: no account copy exists

_CONNECT_TIMEOUT = 2.0  # an unreachable host must not hold up `add` and `remove` for the whole request timeout


def _request_timeout(timeout: float) -> httpx.Timeout:
    return httpx.Timeout(timeout, connect=min(_CONNECT_TIMEOUT, timeout))


def _log_failure(message: str, *args) -> None:
    """One warning line, and the traceback only when debug logging is on (a network error is not a bug)."""
    logger.warning(message, *args)
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug("details of the failure above", exc_info=True)


def push_note(outcome) -> str | None:
    """The one-line message for a push outcome, or None when there is nothing to tell the user."""
    if outcome == OFFLINE:
        return (
            "Saved locally. Could not reach your Aletheore account (offline?); "
            "it will sync the next time you run aletheore login."
        )
    if outcome == UNAUTHORIZED:
        return (
            "Saved locally. Your Aletheore login is no longer valid (revoked or replaced); "
            "run aletheore login and it will sync."
        )
    if outcome == SERVER_ERROR:
        return (
            "Saved locally. Your Aletheore account returned an error; "
            "it will sync the next time you run aletheore login."
        )
    return None


def delete_note(outcome) -> str | None:
    """The one-line message for a delete outcome. The account copy still exists whenever there is a message."""
    if outcome == OFFLINE:
        return (
            "Removed locally. Could not reach your Aletheore account (offline?); the copy on your account still "
            "exists and will be removed the next time you run aletheore login."
        )
    if outcome == UNAUTHORIZED:
        return (
            "Removed locally. Your Aletheore login is no longer valid (revoked or replaced); the copy on your "
            "account still exists and will be removed after you run aletheore login."
        )
    if outcome == SERVER_ERROR:
        return (
            "Removed locally. Your Aletheore account returned an error; the copy on your account still exists "
            "and will be removed the next time you run aletheore login."
        )
    if outcome == LOGGED_OUT:
        return (
            "Removed locally. You are not logged in, so the copy on your account still exists; "
            "it will be removed the next time you run aletheore login."
        )
    return None


def push_custom_skill_best_effort(name: str, content: str, timeout: float = 5.0) -> str | None:
    """Fire-and-forget push of one custom skill, called right after `add`.
    Never raises: a token-less machine, an offline machine, and a server
    error are all just "didn't sync this time", not a failure the caller
    needs to handle. Returns what happened (SYNCED, LOGGED_OUT, OFFLINE,
    UNAUTHORIZED or SERVER_ERROR) so the caller can say so in one line."""
    token = _personal_token()
    if token is None:
        return LOGGED_OUT
    try:
        response = httpx.put(
            f"{_api_base_url()}/v1/custom-skills/{name}",
            json={"content": content},
            headers={"Authorization": f"Bearer {token}"},
            timeout=_request_timeout(timeout),
        )
        if response.status_code // 100 != 2:
            logger.debug("push of custom skill '%s' failed: server returned %s", name, response.status_code)
            return UNAUTHORIZED if response.status_code == 401 else SERVER_ERROR
        updated_at = response.json().get("updated_at")
        _record_sync_state(name, updated_at, _content_hash(content))
        return SYNCED
    except httpx.HTTPError:
        logger.debug("push of custom skill '%s' could not reach the server", name, exc_info=True)
        return OFFLINE
    except Exception:
        logger.debug("push of custom skill '%s' failed", name, exc_info=True)
        return SERVER_ERROR


def delete_custom_skill_best_effort(name: str, timeout: float = 5.0) -> str | None:
    """Fire-and-forget delete of one custom skill, called right after a
    local `remove`. Never raises: a token-less machine, an offline
    machine, and a server error are all just "didn't sync this time", not
    a failure the caller needs to handle. Returns what happened, like
    push_custom_skill_best_effort (LOGGED_OUT only when a pending-delete
    tombstone was left because the skill had been synced before).

    A 204 and a 404 both mean the server no longer has it (a 404 is just
    "already gone" from this function's point of view, not an error) -
    either way, clear any sync-state entry for `name` so a future
    pull-merge doesn't think it's still tracking a synced copy, and clear
    any pending-delete tombstone entry. Any other outcome (network
    exception, 500, etc.) means the delete didn't reach the server: record
    `name` in the pending-deletes tombstone instead, so the next
    pull-merge retries it and - critically - doesn't resurrect it locally
    in the meantime."""
    token = _personal_token()
    if token is None:
        # Logged out: nothing can reach the server now, but a skill that was synced before must not be pulled
        # back from the account at the next login, so leave a tombstone for it.
        if name in _load_sync_state():
            _record_pending_delete(name)
            return LOGGED_OUT
        return NOTHING_TO_DO
    try:
        response = httpx.delete(
            f"{_api_base_url()}/v1/custom-skills/{name}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=_request_timeout(timeout),
        )
        if response.status_code == 204 or response.status_code == 404:
            sync_state = _load_sync_state()
            if sync_state.pop(name, None) is not None:
                _save_sync_state(sync_state)
            _clear_pending_delete(name)
            return SYNCED
        logger.debug("delete of custom skill '%s' failed: server returned %s", name, response.status_code)
        _record_pending_delete(name)
        return UNAUTHORIZED if response.status_code == 401 else SERVER_ERROR
    except httpx.HTTPError:
        logger.debug("delete of custom skill '%s' could not reach the server", name, exc_info=True)
        _record_pending_delete(name)
        return OFFLINE
    except Exception:
        logger.debug("delete of custom skill '%s' failed", name, exc_info=True)
        _record_pending_delete(name)
        return SERVER_ERROR


def _fetch_skill_content(name: str, headers: dict, timeout: float) -> str:
    response = httpx.get(
        f"{_api_base_url()}/v1/custom-skills/{name}", headers=headers, timeout=timeout
    )
    response.raise_for_status()
    return response.json()["content"]


def _push_and_record(name: str, content: str, headers: dict, timeout: float, sync_state: dict) -> None:
    response = httpx.put(
        f"{_api_base_url()}/v1/custom-skills/{name}",
        json={"content": content},
        headers=headers,
        timeout=timeout,
    )
    response.raise_for_status()
    updated_at = response.json().get("updated_at")
    sync_state[name] = {"synced_at": updated_at, "content_hash": _content_hash(content)}
    _save_sync_state(sync_state)


def _backup_server_copy(name: str, local_content: str, headers: dict, timeout: float) -> None:
    """Save the server's current copy of `name` next to the local file before
    a local-wins push overwrites it, so a push never silently destroys an edit
    made on another machine. Raises if the server copy cannot be fetched, which
    stops the push: better to skip one skill this run than overwrite what we
    could not back up. Nothing is written when the two copies already match."""
    server_content = _fetch_skill_content(name, headers, timeout)
    if server_content == local_content:
        return
    backup_path = skill_hub.write_backup(name, "server", server_content)
    logger.warning(
        "custom skill '%s' was also changed on your account (another machine); "
        "your local version is being pushed over it - the account copy was saved to %s",
        name,
        backup_path.name,
    )


def _drop_locally_deleted_elsewhere(name: str, local_content: str, sync_state: dict) -> None:
    """The server no longer lists `name`, this machine last synced it, and the
    local copy is unchanged since: it was deleted from another machine. Mirror
    that delete here (keeping a .md.bak) instead of re-uploading it."""
    backup_path = skill_hub.write_backup(name, "deleted", local_content)
    skill_hub.custom_skills_dir().joinpath(f"{name}.md").unlink(missing_ok=True)
    sync_state.pop(name, None)
    _save_sync_state(sync_state)
    logger.warning(
        "custom skill '%s' was deleted from your account on another machine - "
        "removed it here too (copy kept at %s)",
        name,
        backup_path.name,
    )


def _merge_one_server_skill(
    name: str, entry: dict, still_pending: set, sync_state: dict, headers: dict, timeout: float
) -> None:
    """Merge one skill the server lists. See the branch comments below."""
    server_updated_at = entry.get("updated_at")
    local_content = skill_hub.read_custom_skill_file(name)
    state_entry = sync_state.get(name)

    if local_content is None:
        if name in still_pending:
            # This machine deleted it locally and the delete still
            # hasn't reached the server (the flush above just
            # retried and failed again) - the server's list still
            # contains it, but pulling it back down now would
            # silently undo the user's own `remove`. Skip branch 1
            # for this name for the rest of this run.
            return
        # Branch 1: local content missing entirely - pull.
        content = _fetch_skill_content(name, headers, timeout)
        skill_hub.write_custom_skill_file(name, content)
        sync_state[name] = {
            "synced_at": server_updated_at,
            "content_hash": _content_hash(content),
        }
        _save_sync_state(sync_state)
        return

    if state_entry is None:
        # Branch 2: present locally but never synced from this
        # machine before - local predates any sync relationship,
        # so it wins (after saving the account copy if it differs).
        _backup_server_copy(name, local_content, headers, timeout)
        _push_and_record(name, local_content, headers, timeout, sync_state)
        return

    if _content_hash(local_content) != state_entry.get("content_hash"):
        # Branch 3: local was edited since the last sync (by `add`,
        # by hand, whatever) - the content-hash check, not a
        # timestamp comparison, is what decides this: local wins
        # and gets pushed regardless of what the server's
        # updated_at says. If the server also moved on, save its copy
        # first so the push never silently destroys another machine's edit.
        if _is_newer(server_updated_at, state_entry.get("synced_at")):
            _backup_server_copy(name, local_content, headers, timeout)
        _push_and_record(name, local_content, headers, timeout, sync_state)
        return

    if _is_newer(server_updated_at, state_entry.get("synced_at")):
        # Branch 4: the server changed since we last synced and we
        # haven't touched our copy - pull. This is the one branch
        # that overwrites existing local content with something
        # that arrived over the network, so harden it: back up the
        # current content first and log a visible notice.
        backup_path = skill_hub.write_backup(name, "synced", local_content)
        logger.warning(
            "custom skill '%s' was updated from your account (synced from "
            "another machine) - previous local content saved to %s",
            name,
            backup_path.name,
        )
        content = _fetch_skill_content(name, headers, timeout)
        skill_hub.write_custom_skill_file(name, content)
        sync_state[name] = {
            "synced_at": server_updated_at,
            "content_hash": _content_hash(content),
        }
        _save_sync_state(sync_state)
        return

    # Branch 5: hash matches and the server isn't newer - already
    # in sync, no-op.


def _handle_account_switch(account_id: str | None) -> None:
    """Custom skills on a machine belong to one Aletheore account at a time.

    If this machine was last synced with a different account, uploading its
    skills into the new account or deleting them because the new account's
    list lacks them would both be wrong. Move them to a backup folder, drop
    the sync bookkeeping, and start clean with the new account's skills.
    Servers that do not send an account id leave things as they were.
    """
    if not account_id:
        return
    account_path = skill_hub.custom_skills_dir() / _SYNC_ACCOUNT_FILENAME
    try:
        previous = account_path.read_text(encoding="utf-8").strip()
    except OSError:
        previous = ""
    if previous and previous != account_id:
        directory = skill_hub.custom_skills_dir()
        # Named by time, not by account id: the id is only used to detect the switch.
        backup_dir = directory.parent / f"{directory.name}-other-account-{int(time.time())}.bak"
        backup_dir.mkdir(parents=True, exist_ok=True)
        for entry in list(directory.iterdir()):
            if entry.is_file() and entry.name != _SYNC_ACCOUNT_FILENAME:
                entry.replace(backup_dir / entry.name)
        logger.warning(
            "this machine's custom skills were synced with a different Aletheore account - "
            "they were moved to %s and were not uploaded to the account you just logged in with",
            backup_dir,
        )
    directory = skill_hub.custom_skills_dir()
    directory.mkdir(parents=True, exist_ok=True)
    account_path.write_text(account_id, encoding="utf-8")


def _check_server_name(name) -> None:
    """A name the server lists becomes a local file name, so it gets the full rules for a new name (length cap,
    no Windows device names). The one exception is a name this machine already holds, saved by an older version."""
    try:
        skill_hub.sanitize_skill_name(name)
    except ValueError:
        if not (isinstance(name, str) and name in skill_hub.list_custom_skill_names()):
            raise
        skill_hub.sanitize_skill_name(name, existing=True)


def _newer_entry(a: dict, b: dict) -> dict:
    """Of two server entries whose names differ only in case, the one updated last; a tie (or an unreadable
    timestamp) goes to the name that sorts first, so every machine keeps the same one."""
    ta, tb = _parse_timestamp(a.get("updated_at")), _parse_timestamp(b.get("updated_at"))
    if ta is not None and tb is not None and ta != tb:
        return a if ta > tb else b
    return a if a["name"] < b["name"] else b


def _resolve_case_collisions(entries: list, local_names: list[str]) -> list:
    """Drop the server entries that would share a file with another skill on a case-insensitive filesystem.

    Two server names that differ only in case keep the newest one. A server name that differs only in case from a
    skill already saved here is skipped, because writing it would overwrite that file. Each skipped name gets a
    one-line warning; nothing is written or overwritten for it."""
    groups: dict[str, list] = {}
    for entry in entries:
        groups.setdefault(skill_hub.name_key(entry["name"]), []).append(entry)
    local_by_key: dict[str, list[str]] = {}
    for local in local_names:
        local_by_key.setdefault(skill_hub.name_key(local), []).append(local)
    kept = []
    for key, group in groups.items():
        winner = group[0]
        for other in group[1:]:
            winner = _newer_entry(winner, other)
        for entry in group:
            if entry is not winner:
                logger.warning(
                    "skill hub sync: skipped custom skill '%s' from your account because '%s' differs from it only "
                    "in capital letters and is newer (the two would share one file on macOS and Windows)",
                    entry["name"],
                    winner["name"],
                )
        clashing = [local for local in local_by_key.get(key, []) if local != winner["name"]]
        if clashing:
            logger.warning(
                "skill hub sync: skipped custom skill '%s' from your account because '%s' is saved here and "
                "differs from it only in capital letters",
                winner["name"],
                clashing[0],
            )
            continue
        kept.append(winner)
    return kept


def pull_merge_custom_skills(timeout: float = 10.0) -> None:
    """Run once at login. Requires a saved personal token - returns
    immediately (no network call) without one, since login's caller only
    calls this once it has minted/loaded a token, but this stays safe
    either way. Never raises: a network failure anywhere in here is just
    "didn't merge this time", logged and swallowed, not something login
    should fail over."""
    token = _personal_token()
    if token is None:
        return
    try:
        headers = {"Authorization": f"Bearer {token}"}

        def _list_server() -> dict:
            listed = httpx.get(
                f"{_api_base_url()}/v1/custom-skills", headers=headers, timeout=timeout
            )
            listed.raise_for_status()
            return listed.json()

        # Learn which account this token belongs to before touching anything:
        # pending deletes and sync bookkeeping from a previous account must not
        # be applied to this one.
        listing = _list_server()
        _handle_account_switch(listing.get("account_id"))

        # Flush pending deletes before merging - a name that still fails to
        # delete here must not have branch 1 below pull it back down this run,
        # even though the server's list still contains it.
        pending_before = _load_pending_deletes()
        for pending_name in pending_before:
            delete_custom_skill_best_effort(pending_name, timeout=timeout)
        still_pending = _load_pending_deletes()
        if pending_before:
            listing = _list_server()  # the flush changed what the server holds
        server_skills = listing.get("skills", [])
        sync_state = _load_sync_state()
        seen_names = set()

        valid_entries = []
        for entry in server_skills:
            name = entry.get("name") if isinstance(entry, dict) else None
            try:
                if not isinstance(name, str):
                    raise ValueError("entry without a name")
                _check_server_name(name)
            except ValueError:
                logger.warning("skill hub sync: ignoring unsafe skill name from server: %r", name)
                continue
            valid_entries.append(entry)
        local_names = skill_hub.list_custom_skill_names()
        server_keys = {skill_hub.name_key(e["name"]) for e in valid_entries}
        for entry in _resolve_case_collisions(valid_entries, local_names):
            name = entry["name"]
            seen_names.add(name)
            try:
                _merge_one_server_skill(name, entry, still_pending, sync_state, headers, timeout)
            except Exception:
                # One skill failing (a bad fetch, a disk error) must not skip
                # the rest of the merge or the offline-push loop below.
                _log_failure("skill hub sync: could not merge custom skill '%s'", name)
        # Any local custom skill the server's list didn't contain at all -
        # added locally while fully offline, never pushed. Same
        # push-and-record-state logic as the "never synced" branch above.
        pushed_keys: set[str] = set()
        for name in sorted(skill_hub.list_custom_skill_names()):
            if name in seen_names:
                continue
            key = skill_hub.name_key(name)
            if key in server_keys or key in pushed_keys:
                # The account already holds this name in another case, or an earlier local name with the same
                # letters was pushed: uploading it would create a second skill that shares a file on macOS and
                # Windows. Keep the local file, upload nothing.
                logger.warning(
                    "skill hub sync: did not upload custom skill '%s' because another skill differs from it only "
                    "in capital letters (the account keeps the newest of such names). Rename '%s' to keep your "
                    "local edits on your account",
                    name,
                    name,
                )
                continue
            try:
                local_content = skill_hub.read_custom_skill_file(name)
                if local_content is None:
                    continue
                state_entry = sync_state.get(name)
                if state_entry is not None and _content_hash(local_content) == state_entry.get("content_hash"):
                    # Synced here before, unchanged since, and the server no
                    # longer lists it: it was deleted from another machine.
                    # Mirror the delete rather than re-uploading it.
                    _drop_locally_deleted_elsewhere(name, local_content, sync_state)
                    continue
                # Never synced, or edited here after the remote delete: push.
                _push_and_record(name, local_content, headers, timeout, sync_state)
                pushed_keys.add(key)  # only a real upload uses up the name
            except Exception:
                _log_failure("skill hub sync: could not merge custom skill '%s'", name)
    except Exception:
        _log_failure("skill hub pull-merge failed")
