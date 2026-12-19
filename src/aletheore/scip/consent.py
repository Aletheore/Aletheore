"""Who may let a scan download tools and run a project's build for exact call edges.

Two separate decisions, because they carry separate risks:

- Downloads (about 2.5 GB if every language is used) are the user's call, made once and kept in their own folder.
- Running a project's own build (Rust, C#) is arbitrary code from the repository's author, so it is decided per
  repository and never by the repository itself: `.aletheore.json` may lower the mode but cannot raise it.

With no terminal to ask on (CI, the GitHub Action, a worker, `watch`, the MCP server) nothing is assumed: a scan uses
only tools that are already cached and does not run any project build. `--exact-edges` is the explicit way to say yes.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import provision
from .run import INDEXERS, _present

DOWNLOAD_QUESTION = (
    "Exact call edges need language tools and runtimes that are not downloaded yet (up to about 2.5 GB, from the "
    "tools' own release pages; nothing about your repository is sent). Download them when needed?"
)
BUILD_QUESTION = (
    "{languages} exact analysis runs this project's own build, which executes code from the repository. "
    "Run it for this repository?"
)


@dataclass(frozen=True)
class Plan:
    mode: str                 # "all", "safe" or "off"
    downloads: bool           # may a missing tool or runtime be fetched
    notes: tuple[str, ...] = ()


def _state_file() -> Path:
    """Kept apart from the tool cache (a restored CI cache must not be able to pre-answer the questions)."""
    return Path(os.environ.get("ALETHEORE_CONSENT_FILE") or Path.home() / ".aletheore" / "exact-edges-consent.json")


def _load() -> dict:
    """The saved answers, or {} when the file is missing, unreadable, of the wrong shape, or not private to this user."""
    path = _state_file()
    try:
        st = path.stat()
        if os.name != "nt" and (st.st_uid != os.getuid() or st.st_mode & 0o022):
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    clean: dict = {}
    if isinstance(data.get("downloads"), bool):
        clean["downloads"] = data["downloads"]
    builds = data.get("builds")
    if isinstance(builds, dict):
        clean["builds"] = {k: v for k, v in builds.items() if isinstance(k, str) and isinstance(v, str)}
    return clean


def _save(data: dict) -> None:
    path = _state_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, sort_keys=True))
    except OSError:
        pass  # an answer that cannot be kept is asked again next time


_BUILD_FILES = ("Cargo.toml", "Cargo.lock", "rust-toolchain", "rust-toolchain.toml", "build.rs", "config.toml", "config",
                "global.json", "NuGet.config", "nuget.config", "packages.lock.json")
_BUILD_SUFFIXES = (".csproj", ".fsproj", ".vbproj", ".sln", ".slnx", ".props", ".targets")
_SKIP_DIRS = {".git", "node_modules", "target", "bin", "obj", ".aletheore", "dist", "build"}
_FINGERPRINT_MAX_FILES = 2000
_FINGERPRINT_MAX_BYTES = 1 << 20


def _build_fingerprint(repo: Path) -> str:
    """Hash of the files that decide what a Rust or C# analysis executes (manifests, build scripts, MSBuild and cargo
    configuration), so a yes given to one version of a repository does not carry over to a changed one."""
    h = hashlib.sha256()
    seen = 0
    stack = [repo]
    while stack and seen < _FINGERPRINT_MAX_FILES:
        here = stack.pop()
        try:
            entries = sorted(here.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                h.update(f"link:{entry.relative_to(repo)}".encode())
            elif entry.is_dir():
                if entry.name not in _SKIP_DIRS or entry.name == ".cargo":
                    stack.append(entry)
            elif entry.name in _BUILD_FILES or entry.suffix in _BUILD_SUFFIXES:
                seen += 1
                try:
                    h.update(str(entry.relative_to(repo)).encode())
                    h.update(entry.read_bytes()[:_FINGERPRINT_MAX_BYTES])
                except OSError:
                    h.update(b"unreadable")
    return h.hexdigest()


def _needs_download(repo: Path) -> bool:
    return any(_present(repo, s) and not provision._entry(provision.TOOLS[s.tool]).is_file() for s in INDEXERS)


def _build_languages(repo: Path) -> list[str]:
    return [s.language for s in INDEXERS if s.runs_project_code and _present(repo, s)]


def resolve(repo: Path, flag: bool | None, repo_mode: str, interactive: bool,
            ask: Callable[[str], bool] | None = None, sandboxed: bool = False) -> Plan:
    """The mode and download permission for one scan.

    `flag` (the user's own words) is --exact-edges (True), --no-exact-edges (False) or unset (None); `repo_mode` is the repository's own
    exact_edges.mode, which can only lower what the user allows."""
    if os.environ.get("ALETHEORE_NO_EXACT_EDGES") or flag is False:
        return Plan("off", False)
    if flag is True:
        return Plan("all", True)  # the user typed it: that is the consent, whatever the repository's file says
    if repo_mode == "off":
        return Plan("off", False)

    key = str(repo.resolve())
    state = _load()
    before = json.dumps(state, sort_keys=True)
    notes: list[str] = []
    can_ask = interactive and ask is not None

    downloads = state.get("downloads")
    if downloads is None and _needs_download(repo):
        if can_ask:
            downloads = bool(ask(DOWNLOAD_QUESTION))
            state["downloads"] = downloads
        else:
            downloads = False
            notes.append("exact analysis uses only tools already downloaded here; run a scan in a terminal or pass "
                         "--exact-edges to allow downloads")
    elif downloads is None:
        downloads = False  # nothing to fetch, so nothing was asked and nothing is recorded

    mode = "safe"
    languages = _build_languages(repo)
    if repo_mode == "all" and languages and sandboxed:
        mode = "all"  # the build runs in a sandbox with no network and no writes outside the output folder: nothing to ask
    elif repo_mode == "all" and languages:
        builds = state.get("builds", {})
        fingerprint = _build_fingerprint(repo)
        # a saved yes counts only for the same build files, and only when there is someone to have been asked: with no
        # terminal the only way to allow a build is --exact-edges
        allowed = can_ask and builds.get(key) == fingerprint
        if not allowed and can_ask:
            changed = key in builds
            question = BUILD_QUESTION.format(languages=" and ".join(l.capitalize() for l in languages))
            if changed:
                question = "This repository's build files changed since you last allowed this. " + question
            allowed = bool(ask(question))
            if allowed:
                state["builds"] = {**builds, key: fingerprint}
            elif changed:
                state["builds"] = {k: v for k, v in builds.items() if k != key}
        if allowed:
            mode = "all"
    elif repo_mode == "all":
        mode = "all"  # no language here runs project code, so there is nothing to ask about
    if json.dumps(state, sort_keys=True) != before:
        _save(state)
    return Plan(mode, bool(downloads), tuple(notes))
