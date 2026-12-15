"""Who may let a scan download tools and run a project's build for exact call edges.

Two separate decisions, because they carry separate risks:

- Downloads (about 2.5 GB if every language is used) are the user's call, made once and kept in their own folder.
- Running a project's own build (Rust, C#) is arbitrary code from the repository's author, so it is decided per
  repository and never by the repository itself: `.aletheore.json` may lower the mode but cannot raise it.

With no terminal to ask on (CI, the GitHub Action, a worker, `watch`, the MCP server) nothing is assumed: a scan uses
only tools that are already cached and does not run any project build. `--exact-edges` is the explicit way to say yes.
"""
from __future__ import annotations

import json
import os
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
    return provision.cache_root() / "consent.json"


def _load() -> dict:
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    try:
        _state_file().parent.mkdir(parents=True, exist_ok=True)
        _state_file().write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    except OSError:
        pass  # an answer that cannot be kept is asked again next time


def _needs_download(repo: Path) -> bool:
    return any(_present(repo, s) and not provision._entry(provision.TOOLS[s.tool]).is_file() for s in INDEXERS)


def _build_languages(repo: Path) -> list[str]:
    return [s.language for s in INDEXERS if s.runs_project_code and _present(repo, s)]


def resolve(repo: Path, flag: bool | None, repo_mode: str, interactive: bool,
            ask: Callable[[str], bool] | None = None) -> Plan:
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
    if repo_mode == "all" and languages:
        builds = state.get("builds", {})
        allowed = builds.get(key)
        if allowed is None and can_ask:
            allowed = bool(ask(BUILD_QUESTION.format(languages=" and ".join(l.capitalize() for l in languages))))
            state["builds"] = {**builds, key: allowed}
        if allowed:
            mode = "all"
    elif repo_mode == "all":
        mode = "all"  # no language here runs project code, so there is nothing to ask about
    if json.dumps(state, sort_keys=True) != before:
        _save(state)
    return Plan(mode, bool(downloads), tuple(notes))
