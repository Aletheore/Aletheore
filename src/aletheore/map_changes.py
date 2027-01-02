"""What changed since the last scan, for the dashboard's Changed lens. Prefers comparing the two most recent scans
(exact for files, and for functions by name and size so a pure line shift is not a change); with no earlier scan it
falls back to the git working tree (uncommitted files only, no functions); with neither it says it is unavailable."""

from __future__ import annotations

import json
import subprocess  # nosec B404 - runs git with literal argument lists, never a shell
from pathlib import Path

from aletheore.code_graph_diff import module_content_hash
from aletheore.git_exec import git_executable
from aletheore.history import list_snapshots


def _usable(snap) -> bool:
    modules = ((snap.get("repository") or {}).get("modules")) if isinstance(snap, dict) else None
    return isinstance(modules, list) and all(isinstance(m, dict) for m in modules)


def previous_evidence(repo_path: Path, evidence: dict) -> dict | None:
    """The newest saved scan older than `evidence`; the snapshot of the current scan itself is skipped. A snapshot
    that is damaged or shaped wrongly is passed over rather than taking the map down."""
    current = evidence.get("scanned_at") or ""
    try:
        paths = list_snapshots(Path(repo_path))
    except Exception:  # noqa: BLE001 - one unreadable history file must never break the map
        return None
    for path in reversed(paths):
        try:
            snap = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if _usable(snap) and str(snap.get("scanned_at") or "") < str(current):
            return snap
    return None


def _modules(evidence: dict) -> dict[str, dict]:
    return {m["path"]: m for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path")}


def _function_prints(module: dict) -> set[tuple]:
    # Name, size and parameters: editing a function changes these, inserting lines above it does not.
    return {
        (f.get("name"), (f.get("end_line") or 0) - (f.get("start_line") or 0), str(f.get("params")))
        for f in (module.get("symbols") or {}).get("functions") or []
    }


def _from_snapshots(evidence: dict, previous: dict) -> dict:
    old, new = _modules(previous), _modules(evidence)
    files: dict[str, str] = {}
    functions: dict[str, list[str]] = {}
    for path, mod in new.items():
        if path not in old:
            files[path] = "added"
        elif module_content_hash(mod) != module_content_hash(old[path]):
            files[path] = "modified"
            moved = {p[0] for p in _function_prints(mod) ^ _function_prints(old[path]) if p[0]}
            names = sorted(f["name"] for f in (mod.get("symbols") or {}).get("functions") or []
                           if f.get("name") in moved)
            if names:
                functions[path] = sorted(set(names))
    for path in old:
        if path not in new:
            files[path] = "deleted"
    return {"source": "snapshot", "since": previous.get("scanned_at"), "files": files, "functions": functions}


def _show_prefix(repo_path: Path) -> str:
    """The scan folder's path inside its git checkout ("sub/" when scanning a subfolder, "" at the top)."""
    try:
        return subprocess.run(  # nosec B603 - argv[0] is git_executable(); every argument is a literal
            [git_executable(), "--no-optional-locks", "rev-parse", "--show-prefix"], cwd=repo_path,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return ""


def _from_working_tree(repo_path: Path) -> dict | None:
    # --no-optional-locks: `git status` would otherwise refresh .git/index and hold index.lock, which a read-only
    # dashboard must not do (and which can make the person's own git command fail while it runs).
    try:
        out = subprocess.run(  # nosec B603 - argv[0] is git_executable(); every argument is a literal
            [git_executable(), "--no-optional-locks", "status", "--porcelain", "-z", "--untracked-files=all"],
            cwd=repo_path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return None
    prefix = _show_prefix(repo_path)
    files: dict[str, str] = {}
    entries = [e for e in out.split("\0") if e]
    i = 0
    while i < len(entries):
        code, path = entries[i][:2], entries[i][3:]
        if code[0] in "RC":
            i += 1  # the next entry is the rename's origin
        i += 1
        if prefix:
            if not path.startswith(prefix):
                continue  # outside the scanned folder
            path = path[len(prefix):]
        files[path] = "added" if "?" in code or "A" in code else "deleted" if "D" in code else "modified"
    return {"source": "working-tree", "since": None, "files": files, "functions": {}}


def changed_since_scan(repo_path: Path, evidence: dict, previous: dict | None) -> dict:
    if previous is not None:
        return _from_snapshots(evidence, previous)
    tree = _from_working_tree(Path(repo_path))
    if tree is not None:
        return tree
    return {"unavailable": "There is no earlier scan to compare with and this folder is not a git checkout. "
                           "Scan again after making changes."}


def annotate_detail(detail: dict, changes: dict) -> None:
    """Mark each file (and function) in a /api/node payload with what changed, in place."""
    files = changes.get("files") or {}
    functions = changes.get("functions") or {}
    for f in detail.get("files") or []:
        f["change"] = files.get(f["path"])
        names = set(functions.get(f["path"], []))
        for fn in f.get("funcs") or []:
            fn["changed"] = fn.get("name") in names


# ---------------------------------------------------------------- branch / PR overlay
import re

_REF_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@^~{}+-]{0,199}$")  # never a leading dash, never a space or shell character
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class OverlayError(ValueError):
    """A problem the person can fix (a mistyped branch, no git); the message is written for them."""


def _git(repo_path: Path, *args: str) -> str:
    try:
        result = subprocess.run([git_executable(), *args], cwd=repo_path,  # nosec B603 - fixed git arguments; refs are validated by _REF_OK and passed as arguments, never a shell
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            raise OverlayError("git took too long to answer; try again, or pick a smaller branch.") from exc
        raise OverlayError("git could not be run here.") from exc
    if result.returncode != 0:
        raise OverlayError(result.stderr.strip() or "git failed")
    return result.stdout


def _check_ref_format(ref: str) -> None:
    if not isinstance(ref, str) or not _REF_OK.match(ref):
        raise OverlayError(f"{str(ref)[:40]!r} is not a valid branch, tag or commit name.")


def _check_ref(repo_path: Path, ref: str) -> None:
    try:
        _git(repo_path, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    except OverlayError as exc:
        raise OverlayError(f"{ref!r} is not a branch, tag or commit in this repository.") from exc


def _diff_path(raw: str) -> str | None:
    """The file named by a `+++ ` header: git quotes odd names in C style and adds a trailing tab to names with spaces."""
    raw = raw.rstrip("\t")
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        raw = bytes(raw[1:-1], "utf-8").decode("unicode_escape").encode("latin-1", "replace").decode("utf-8", "replace")
    return raw[2:] if raw.startswith("b/") else None


def _changed_ranges(diff_text: str) -> dict[str, list[tuple[int, int]]]:
    ranges: dict[str, list[tuple[int, int]]] = {}
    current = None
    previous = ""
    for line in diff_text.splitlines():
        # A file header is `+++ ` straight after `--- `; an added line whose text starts with "++ " is not one.
        if line.startswith("+++ ") and previous.startswith("--- "):
            current = _diff_path(line[4:])
        elif current and (m := _HUNK.match(line)):
            start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            ranges.setdefault(current, []).append((start, start + max(count, 1) - 1))
        previous = line
    return ranges


def overlay_for_diff(repo_path: Path, evidence: dict, base: str, head: str) -> dict:
    """What a branch or PR (base...head) touches, mapped onto the scan: changed files, the functions whose line
    ranges the hunks overlap, the subsystems they sit in, and the subsystems that import them. Function ranges come
    from the scan, so they are right when the scan was taken at `head` and approximate otherwise."""
    from aletheore.map_detail import subsystem_impact
    from aletheore.map_model import assign_nodes, build_map

    repo_path = Path(repo_path)
    _check_ref_format(base)
    _check_ref_format(head)
    try:
        _git(repo_path, "rev-parse", "--is-inside-work-tree")
    except OverlayError as exc:
        raise OverlayError("This folder is not a git checkout, so there is no branch to compare.") from exc
    _check_ref(repo_path, base)
    _check_ref(repo_path, head)

    status_out = _git(repo_path, "diff", "--name-status", "-z", "-M", "--no-ext-diff", "--relative", f"{base}...{head}")
    files: dict[str, str] = {}
    parts = [p for p in status_out.split("\0") if p]
    i = 0
    while i < len(parts):
        code = parts[i][0]
        if code in "RC":
            if i + 2 >= len(parts):
                break
            files[parts[i + 2]] = "renamed" if code == "R" else "added"
            i += 3
        else:
            if i + 1 >= len(parts):
                break
            files[parts[i + 1]] = {"A": "added", "D": "deleted", "M": "modified"}.get(code, "modified")
            i += 2
    ranges = _changed_ranges(_git(repo_path, "-c", "core.quotePath=false", "diff", "-U0", "--no-color", "--no-ext-diff",
                                  "--src-prefix=a/", "--dst-prefix=b/", "--relative", f"{base}...{head}"))

    modules = {m["path"]: m for m in (evidence.get("repository") or {}).get("modules") or [] if m.get("path")}
    functions: dict[str, list[str]] = {}
    for path, spans in ranges.items():
        if files.get(path) not in ("modified", "renamed") or path not in modules:
            continue
        hit = sorted({f["name"] for f in (modules[path].get("symbols") or {}).get("functions") or []
                      if f.get("name") and f.get("start_line") and f.get("end_line")
                      and any(f["start_line"] <= hi and f["end_line"] >= lo for lo, hi in spans)})
        if hit:
            functions[path] = hit

    owner = assign_nodes(evidence, include_tests=True)
    nodes = sorted({owner[p] for p in files if p in owner})
    model = build_map(evidence, include_tests=True)
    blast: set[str] = set()
    for node in nodes:
        try:
            blast.update(subsystem_impact(model, node, "breaks")["nodes"])
        except ValueError:
            continue
    return {"base": base, "head": head, "files": files, "functions": functions, "nodes": nodes,
            "blast": sorted(blast - set(nodes))}


def compare_maps(old: dict, new: dict) -> dict:
    """What moved between two drawn maps: boxes and arrows that appeared or vanished, arrows whose import count changed,
    and boxes that gained or lost files."""
    old_nodes = {n["id"]: n for n in old.get("nodes") or []}
    new_nodes = {n["id"]: n for n in new.get("nodes") or []}
    old_edges = {(e["a"], e["b"]): e["n"] for e in old.get("edges") or []}
    new_edges = {(e["a"], e["b"]): e["n"] for e in new.get("edges") or []}
    return {
        "added_nodes": sorted(set(new_nodes) - set(old_nodes)),
        "removed_nodes": sorted(set(old_nodes) - set(new_nodes)),
        "added_edges": [{"a": a, "b": b, "n": new_edges[(a, b)]} for a, b in sorted(set(new_edges) - set(old_edges))],
        "removed_edges": [{"a": a, "b": b, "n": old_edges[(a, b)]} for a, b in sorted(set(old_edges) - set(new_edges))],
        "changed_edges": [{"a": a, "b": b, "old": old_edges[(a, b)], "new": new_edges[(a, b)]}
                          for a, b in sorted(set(old_edges) & set(new_edges)) if old_edges[(a, b)] != new_edges[(a, b)]],
        "grown": {i: new_nodes[i]["files"] - old_nodes[i]["files"] for i in sorted(set(old_nodes) & set(new_nodes))
                  if new_nodes[i]["files"] != old_nodes[i]["files"]},
    }


def snapshot_choices(repo_path: Path, evidence: dict) -> list[dict]:
    """Saved scans older than the current one, newest first, as {"name", "scanned_at"} for a picker."""
    current = evidence.get("scanned_at") or ""
    out = []
    for path in reversed(list_snapshots(Path(repo_path))):
        try:
            when = (json.loads(path.read_text(encoding="utf-8")) or {}).get("scanned_at") or ""
        except (OSError, ValueError, AttributeError):
            when = ""
        out.append({"name": path.name, "scanned_at": when, "older": bool(when) and when < current})
    return out


def load_snapshot_for_compare(repo_path: Path, name: str) -> tuple[dict | None, str | None]:
    """(evidence, None) for a saved scan this build can read, else (None, why). `name` must be one of the repo's own
    snapshot files; paths are never accepted."""
    from aletheore.evidence import IncompatibleEvidenceVersionError, MalformedEvidenceError, load_evidence_file

    known = {p.name: p for p in list_snapshots(Path(repo_path))}
    if name not in known:
        return None, "That is not a saved scan of this repository (snapshot not found)."
    try:
        return load_evidence_file(known[name]), None
    except IncompatibleEvidenceVersionError:
        return None, "That scan was written by an incompatible version of Aletheore; re-run a scan to compare against a newer one."
    except (MalformedEvidenceError, ValueError, OSError):
        return None, "That saved scan is damaged or does not match the evidence schema, so it was skipped."
