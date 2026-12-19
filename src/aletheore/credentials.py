import contextlib
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from aletheore.user_paths import user_home

def _default_credentials_path() -> Path:
    home = user_home()
    legacy = home / ".config" / "aletheore" / "credentials.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and not legacy.exists() and sys.platform != "win32":
        return Path(xdg) / "aletheore" / "credentials.json"
    return legacy


DEFAULT_CREDENTIALS_PATH = _default_credentials_path()


def has_api_key(
    env_var: str,
    provider_name: str,
    credentials_path: Path = DEFAULT_CREDENTIALS_PATH,
) -> bool:
    if env_var and os.environ.get(env_var):
        return True
    return _load_saved_key(provider_name, credentials_path) is not None


# Shown wherever an Aletheore API token is obtained (login, the managed-audit
# prompt) and once per run when the hosted embedder is actually used, since a
# token set through ALETHEORE_API_TOKEN never passes through either prompt.
# Saving a token silently switches 'aletheore index' from the local embedder
# to the hosted one, which is the one path where the CLI uploads source code.
HOSTED_EMBEDDINGS_DISCLOSURE = (
    "With an Aletheore token, 'aletheore index' sends chunks of the repository's source code "
    "to Aletheore's hosted embedding service to build the search index. They are embedded and "
    "returned, not stored. Run 'aletheore logout' (or unset ALETHEORE_API_TOKEN) to keep "
    "indexing on this machine."
)


def get_api_key(
    env_var: str,
    provider_name: str,
    credentials_path: Path = DEFAULT_CREDENTIALS_PATH,
    prompt_fn: Callable[[str], str] = input,
    disclosure: str | None = None,
) -> str | None:
    """`disclosure`: shown right before the key is asked for, to say where
    requests made with it will go. Only printed when actually prompting."""
    if env_var:
        env_value = os.environ.get(env_var)
        if env_value:
            return env_value

    saved = _load_saved_key(provider_name, credentials_path)
    if saved:
        return saved

    # A worker process, cron job, or any other non-interactive caller has no
    # one to answer this prompt - input() would block forever (or raise
    # EOFError once stdin closes) rather than fail cleanly. Only guards the
    # real interactive prompt (prompt_fn left at its default); a caller that
    # supplies its own prompt_fn (e.g. a test double) has already opted out
    # of this check.
    if prompt_fn is input and not sys.stdin.isatty():
        return None

    if disclosure:
        print(disclosure)
    key_prompt = (
        f"No {env_var} found. Enter your {provider_name} API key "
        f"(or press Enter to cancel): "
    )
    # A real terminal prompt must not echo the secret into the screen/scrollback.
    entered = (getpass.getpass(key_prompt) if prompt_fn is input else prompt_fn(key_prompt)).strip()
    if not entered:
        return None

    choice = (
        prompt_fn(
            f"Save this key locally for future {provider_name} runs, or use it once? "
            f"[save/once]: "
        )
        .strip()
        .lower()
    )
    if choice == "save":
        _save_key(provider_name, entered, credentials_path)

    return entered


def _load_saved_key(provider_name: str, credentials_path: Path) -> str | None:
    if not credentials_path.exists():
        return None
    try:
        data = json.loads(credentials_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get(provider_name)
    return value if isinstance(value, str) and value else None


def _write_all(fd: int, data: bytes) -> None:
    """os.write(fd, data) on a regular file can write fewer bytes than
    given - the filesystem running out of space mid-write is the real,
    if rare, case (Flash Review finding) - and the return value has to
    be checked and looped on, or a short write leaves credentials.json
    truncated with incomplete JSON while the call itself returns
    normally, no exception raised."""
    written = 0
    while written < len(data):
        written += os.write(fd, data[written:])


@contextlib.contextmanager
def _locked_rw_credentials_file(credentials_path: Path):
    """Opens credentials_path for read+write under an exclusive advisory
    lock held for the whole read-modify-write, yielding the parsed dict -
    whatever the caller mutates it to is what gets written back on exit.

    Real bug this closes: _save_key/clear_api_key used to read the whole
    file, modify a plain in-memory dict, then write the whole file back
    as three independent, UNLOCKED steps. Two CLI invocations started
    close together (a real, plausible scenario - a user with two
    terminal tabs, or an interactive run overlapping a CI job) could both
    read the file's original state before either wrote, so whichever
    wrote last silently discarded the other's saved key - with no error
    surfaced to the process whose own save call returned normally.
    Confirmed directly: process A saves "anthropic", process B (reading
    that same pre-A state) saves "gemini" - the file ends up holding only
    "gemini"; "anthropic" is gone with no indication it never landed.

    Platform-conditional locking (fcntl on POSIX, msvcrt on Windows)
    matches this module's own established pattern for exactly this kind
    of platform difference - see cli.py's O_NOFOLLOW handling, this CLI
    ships for Windows too (claude-desktop mcp-install is a documented
    Windows target).
    """
    credentials_path.parent.mkdir(parents=True, exist_ok=True)
    # O_CREAT + fchmod before any read locks permissions down for the
    # whole locked section, whether the file is new or pre-existing -
    # same reasoning _write_credentials previously used to avoid ever
    # leaving the file briefly world/group-readable.
    fd = os.open(str(credentials_path), os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        # Real bug found on Windows: os.fchmod doesn't exist there at all
        # (unlike os.chmod, which does but only toggles the read-only
        # attribute, not real POSIX owner/group/other bits) - this call was
        # unconditional, so every credential save/read/clear on Windows
        # crashed with AttributeError before ever reaching the locking
        # below, which *was* already correctly platform-conditional.
        # POSIX-style "restrictive permissions" has no real Windows
        # equivalent to fall back to, so this is skipped there entirely
        # rather than best-effort-approximated with os.chmod.
        if sys.platform != "win32":
            os.fchmod(fd, 0o600)
        else:
            _restrict_windows_acl(credentials_path)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            raw = os.read(fd, os.fstat(fd).st_size)
            try:
                loaded = json.loads(raw) if raw else {}
            except ValueError:
                # Never silently discard an unparseable file: keep a copy so
                # other saved keys can be recovered by hand. `raw` can hold
                # a real (if malformed) secret, so this gets the exact same
                # restrictive-permissions treatment as credentials_path
                # itself above - a plain write_bytes created it at the OS
                # default mode (0644 under the common umask), the one real
                # gap an audit found in this otherwise-locked-down function.
                with contextlib.suppress(OSError):
                    backup_path = credentials_path.with_suffix(".json.bak")
                    # Flash Review catch: O_TRUNC on a path an attacker
                    # pre-planted as a symlink (same credentials directory
                    # this whole function already treats as a locked-down
                    # threat boundary) would follow it and write the raw
                    # secret bytes through to whatever the link points at.
                    # Same O_NOFOLLOW pattern cli.py's own
                    # _write_config_file_no_symlink_follow already uses for
                    # exactly this: POSIX-only, so Windows (which has no
                    # O_NOFOLLOW) checks is_symlink() explicitly instead.
                    no_follow = getattr(os, "O_NOFOLLOW", 0)
                    # Remove whatever is at the path (unlink removes a symlink itself, it never follows it),
                    # then create it with O_EXCL, which refuses to open an existing path, symlink or not.
                    # Unlike an is_symlink() check before an O_TRUNC open, nothing planted between the two
                    # steps can be followed, on Windows (no O_NOFOLLOW) or anywhere else.
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(str(backup_path))
                    backup_fd = os.open(
                        str(backup_path),
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | no_follow | getattr(os, "O_BINARY", 0),
                        0o600,
                    )
                    try:
                        if sys.platform != "win32":
                            os.fchmod(backup_fd, 0o600)
                        else:
                            _restrict_windows_acl(backup_path)
                        _write_all(backup_fd, raw)
                    finally:
                        os.close(backup_fd)
                loaded = {}
            data = loaded if isinstance(loaded, dict) else {}
            yield data
            # Write first, truncate to the new length after: truncating to 0
            # first leaves a window where an interrupt wipes every saved key.
            payload = json.dumps(data, indent=2).encode()
            os.lseek(fd, 0, os.SEEK_SET)
            _write_all(fd, payload)
            os.ftruncate(fd, len(payload))
        finally:
            if sys.platform == "win32":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _restrict_windows_acl(path: Path) -> None:
    """Best effort: drop inherited ACL entries and leave only the current user,
    the Windows analogue of chmod 600. Never blocks saving a key if icacls fails."""
    # The grant goes to the account this process runs as, by its SID, as in
    # council/identity.py. A name can be read as something else: a user name
    # that is also the computer's name (user "sam" on a PC named "SAM") makes
    # icacls grant the computer, and the owner can then no longer read their
    # own credentials.
    # Bandit B607: pass the paths shutil.which just resolved, not bare names -
    # same pattern as search_index.py's ollama/sh resolution.
    icacls = shutil.which("icacls")
    if not icacls:
        return
    principal = None
    # Windows' own whoami: an earlier one on PATH (Git for Windows ships one) does not know /user.
    system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    if whoami := shutil.which("whoami", path=system32):
        with contextlib.suppress(Exception):
            who = subprocess.run(  # nosec B603 - argument list, no shell; whoami resolved inside System32
                [whoami, "/user", "/fo", "csv", "/nh"],
                capture_output=True,
                timeout=10,
                check=True,
            ).stdout
            # whoami prints "domain\user","S-1-5-..."; the name may not be ASCII, the SID always is.
            sid = who.strip().rsplit(b",", 1)[-1].strip(b'" ').decode("ascii", "replace")
            if re.fullmatch(r"S-1-[0-9-]+", sid):
                principal = f"*{sid}"
    if principal is None:
        # No SID: fall back to the account name. os.getlogin() asks Windows
        # for the account actually running this process; USERNAME is an
        # arbitrary, user-settable env var that can be wrong, spoofed, or
        # empty (e.g. in a scheduled task).
        try:
            principal = os.getlogin()
        except OSError:
            principal = os.environ.get("USERNAME")
        if not principal:
            return
    with contextlib.suppress(Exception):
        subprocess.run(  # nosec B603 - argument list, no shell; icacls resolved by shutil.which
            [icacls, str(path), "/inheritance:r", "/grant:r", f"{principal}:F"],
            capture_output=True,
            timeout=10,
            check=False,
        )


def _save_key(provider_name: str, key: str, credentials_path: Path) -> None:
    with _locked_rw_credentials_file(credentials_path) as data:
        data[provider_name] = key


def clear_api_key(provider_name: str, credentials_path: Path = DEFAULT_CREDENTIALS_PATH) -> bool:
    if not credentials_path.exists():
        return False
    removed = False
    with _locked_rw_credentials_file(credentials_path) as data:
        if provider_name in data:
            del data[provider_name]
            removed = True
    return removed


def save_api_token(
    provider_name: str,
    token: str,
    credentials_path: Path | None = None,
) -> None:
    _save_key(provider_name, token, credentials_path or DEFAULT_CREDENTIALS_PATH)
