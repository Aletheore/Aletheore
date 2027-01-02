"""Changed files and line ranges from a unified diff, and the git calls that produce one."""

import re
import subprocess  # nosec B404 - runs git with literal argument lists, never a shell
from dataclasses import dataclass, field
from pathlib import Path

from aletheore.git_exec import git_executable


class DiffError(ValueError):
    """The diff could not be produced: a bad ref, or not a git repository."""


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_len: int
    new_start: int
    new_len: int


@dataclass
class FileChange:
    path: str  # the new path; for a deleted file, the path it had
    old_path: str | None  # None for an added file
    status: str  # "modified" | "added" | "deleted" | "renamed"
    hunks: list[Hunk] = field(default_factory=list)


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_HEADER = re.compile(
    r'^diff --git (?:"a/(?P<aq>(?:[^"\\]|\\.)+)"|a/(?P<a>.+?)) '
    r'(?:"b/(?P<bq>(?:[^"\\]|\\.)+)"|b/(?P<b>.+?))$'
)


_ESCAPE = re.compile(r'\\([0-7]{3}|.)', re.DOTALL)
_SIMPLE = {"t": b"\t", "n": b"\n", "r": b"\r", "a": b"\a", "b": b"\b", "f": b"\f", "v": b"\v"}


def unquote_c_path(body: str) -> str:
    """Git's C-style quoting, decoded in one pass: backslash escapes (quote, backslash, t, n ...) and octal bytes (UTF-8 for non-ASCII names)."""
    def one(match: re.Match) -> str:
        token = match.group(1)
        raw = bytes([int(token, 8)]) if len(token) == 3 and token.isdigit() else _SIMPLE.get(token, token.encode("utf-8"))
        return raw.decode("latin-1")
    return _ESCAPE.sub(one, body.encode("utf-8").decode("latin-1")).encode("latin-1").decode("utf-8", errors="replace")


def _clean_path(raw: str, *, strip_prefix: bool = True, strip_tab: bool = True) -> str | None:
    """A `---`/`+++` path: optional `a/`/`b/` prefix strip, no trailing tab, no C quoting; None for /dev/null.

    `rename from`/`rename to` paths carry no prefix or tab, so pass strip_prefix=False, strip_tab=False:
    a file renamed from a/x.py to b/x.py really is under directories named a and b."""
    # Rename lines are not padded and carry no tab/timestamp, so only the line
    # ending goes: a name that itself ends in a space keeps it.
    path = raw.split("\t")[0].strip() if strip_tab else raw.rstrip("\r\n")
    if path == "/dev/null":
        return None
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        path = unquote_c_path(path[1:-1])
    return path[2:] if strip_prefix and path[:2] in ("a/", "b/") else path


def _parse_header(line: str) -> tuple[str | None, str | None, bool]:
    """Return `(old_path, new_path, has_prefix)` from a `diff --git` header line.

    An unprefixed header cannot be told apart from a prefixed one with certainty
    (for example, an unprefixed rename or copy from `a/...` to `b/...`). That is
    acceptable here because `git_diff_text()` always forces `a/` and `b/` prefixes,
    so only externally supplied diffs rely on this heuristic, and renames take
    their paths from `rename from`/`rename to`.
    """
    # Check unprefixed symmetric headers (`git diff --no-prefix` / `diff.noprefix=true`)
    # first so a path like `a/foo b/bar.py` is not mistaken for prefixed `a/... b/...`.
    body = line[len("diff --git "):]
    mid = (len(body) - 1) // 2
    if len(body) % 2 == 1 and body[mid] == " " and body[:mid] == body[mid + 1:]:
        path = _clean_path(body[:mid], strip_prefix=False, strip_tab=False)
        return path, path, False
    header = _HEADER.match(line)
    if header:
        old = unquote_c_path(header["aq"]) if header["aq"] is not None else header["a"]
        new = unquote_c_path(header["bq"]) if header["bq"] is not None else header["b"]
        return old, new, True
    return None, None, False


def parse_unified_diff(text: str) -> list[FileChange]:
    """The files a diff changes, with the old and new line range of every hunk. Binary files and mode-only
    changes are left out; a rename with no edits is kept (its importers are affected)."""
    changes: list[FileChange] = []
    cur: dict | None = None

    def finish() -> None:
        if cur is None or cur["binary"]:
            return
        status, old, new = cur["status"], cur["old"], cur["new"]
        header_a, header_b = cur["header"]
        if status == "renamed":
            path, old_path = cur["rename_to"], cur["rename_from"]
        elif status == "added":
            path, old_path = new or header_b, None
        elif status == "deleted":
            path = old or header_a
            old_path = path
        else:
            path = new or header_b
            old_path = old or header_a
            if not cur["hunks"]:
                return  # a mode change or similar: nothing in the code moved
        if path:
            changes.append(FileChange(path, old_path, status, cur["hunks"]))

    for line in text.splitlines():
        if line.startswith("diff --git "):
            finish()
            header_a, header_b, has_prefix = _parse_header(line)
            cur = {"status": "modified", "old": None, "new": None, "hunks": [], "binary": False, "rename_from": None,
                   "rename_to": None, "header": (header_a, header_b), "has_prefix": has_prefix}
        elif cur is None:
            continue
        elif line.startswith("new file mode"):
            cur["status"] = "added"
        elif line.startswith("deleted file mode"):
            cur["status"] = "deleted"
        elif line.startswith("rename from "):
            cur["status"], cur["rename_from"] = (
                "renamed",
                _clean_path(line[len("rename from "):], strip_prefix=False, strip_tab=False),
            )
        elif line.startswith("rename to "):
            cur["rename_to"] = _clean_path(line[len("rename to "):], strip_prefix=False, strip_tab=False)
        elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
            cur["binary"] = True
        elif line.startswith("--- ") and not cur["hunks"]:
            cur["old"] = _clean_path(line[4:], strip_prefix=cur["has_prefix"])
        elif line.startswith("+++ ") and not cur["hunks"]:
            cur["new"] = _clean_path(line[4:], strip_prefix=cur["has_prefix"])
        else:
            hunk = _HUNK.match(line)
            if hunk:
                old_len = 1 if hunk.group(2) is None else int(hunk.group(2))
                new_len = 1 if hunk.group(4) is None else int(hunk.group(4))
                cur["hunks"].append(Hunk(int(hunk.group(1)), old_len, int(hunk.group(3)), new_len))
    finish()
    return changes


def _check_ref(ref: str) -> None:
    if not ref or ref.startswith("-") or ".." in ref or any(c.isspace() or c == "\0" for c in ref):
        raise DiffError(f"{ref!r} is not a ref: give a commit id, branch or tag name")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(  # nosec B603 - git_executable() is an absolute path; arguments are literals plus a validated ref
            [git_executable(), "-C", str(repo), "-c", "core.quotepath=off", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DiffError(f"git could not be run: {exc}") from exc


def git_diff_text(repo: Path, base: str | None) -> str:
    """`git diff` as zero-context text: the working tree and index against HEAD when `base` is None, else
    `base...HEAD` (what the current branch changed since it left `base`)."""
    if base is not None:
        _check_ref(base)
    done = _git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "--find-renames",
                "--no-relative", "--inter-hunk-context=0",      # whatever the user's git config says
                "--src-prefix=a/", "--dst-prefix=b/",
                "HEAD" if base is None else f"{base}...HEAD", "--")
    if done.returncode != 0:
        raise DiffError((done.stderr or "git diff failed").strip())
    return done.stdout


def git_prefix(repo: Path) -> str:
    """Where `repo` sits below the top of its git repository: "" at the top, "pkg/" one level down."""
    done = _git(repo, "rev-parse", "--show-prefix")
    if done.returncode != 0:
        raise DiffError((done.stderr or "not a git repository").strip())
    return done.stdout.rstrip("\n")


def git_changes(repo: Path, base: str | None, untracked_from_top: bool = False) -> list[FileChange]:
    """The parsed diff, plus (for the working tree) untracked files as added: `git diff` cannot see them."""
    changes = parse_unified_diff(git_diff_text(repo, base))
    if base is None:
        listed = _git(repo, "ls-files", "--others", "--exclude-standard",
                      *(["--full-name"] if untracked_from_top else []), "-z")
        if listed.returncode == 0:
            changes.extend(FileChange(name, None, "added", []) for name in listed.stdout.split("\0") if name)
    return changes
