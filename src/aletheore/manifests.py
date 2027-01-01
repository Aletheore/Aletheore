"""Dependency manifests at any depth of a repository.

The vulnerability check, the licence check, the unused-dependency check and
monorepo detection used to read manifests at the repository root only, so a
`web/package.json` or a `services/api/requirements.txt` was invisible to them.
This module finds every directory that holds a manifest, skipping vendored,
build, dependency and ignored paths, so each check can run its existing
per-directory parsers on each of them.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Mapping
from functools import lru_cache
from pathlib import Path

from aletheore import tree_walk
from aletheore.repo_config import is_ignored, load_repo_config
from aletheore.scanner.detect import IGNORED_DIRS, _nested_git_roots, git_visible_paths, visible_key

# Exact file names the dependency parsers read (a directory holding any of
# them is a manifest directory), plus the two suffix families.
MANIFEST_FILENAMES = frozenset(
    {
        "package.json", "package-lock.json", "npm-shrinkwrap.json",
        "pnpm-lock.yaml", "yarn.lock", "bun.lock",
        "deno.json", "deno.jsonc", "deno.lock",
        "requirements.txt", "pyproject.toml", "poetry.lock", "uv.lock", "Pipfile", "Pipfile.lock",
        "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "deno.lock",
        "requirements.txt", "pyproject.toml", "setup.cfg", "poetry.lock", "uv.lock", "Pipfile.lock", "pylock.toml",
        "go.mod",
        "Cargo.toml", "Cargo.lock",
        "pom.xml",
        "Gemfile", "Gemfile.lock", "gems.locked",
        "composer.json", "composer.lock",
        "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
        "gradle.lockfile",
        "Package.swift", "Package.resolved",
        "pubspec.yaml", "pubspec.lock",
        "Directory.Packages.props", "packages.lock.json", "packages.config",
        "mix.exs", "mix.lock", "paket.lock", "Podfile", "Podfile.lock",
        "vcpkg.json", "vcpkg-lock.json", "conanfile.txt", "conanfile.py", "conan.lock",
        "Package.resolved",
        "pubspec.lock",
        "Directory.Packages.props", "packages.lock.json",
        "mix.lock",
        "rebar.lock",
        "Manifest.toml",
        "manifest.toml",
        "renv.lock",
        "cabal.project.freeze",
    }
)
NUGET_PROJECT_SUFFIXES = (".csproj", ".fsproj", ".vbproj")
MANIFEST_SUFFIXES = (*NUGET_PROJECT_SUFFIXES, ".gemspec")

# "Project" manifests: ones that declare a package/project of their own (a
# lock file or a settings file alone does not make a package root).
_PROJECT_MANIFESTS = frozenset(
    {
        "package.json", "requirements.txt", "pyproject.toml", "Pipfile", "pubspec.yaml",
        "deno.json", "deno.jsonc",
        "mix.exs", "Podfile", "go.mod", "Cargo.toml", "pom.xml",
        "Gemfile", "composer.json", "build.gradle", "build.gradle.kts",
        "Package.swift",
        "vcpkg.json", "conanfile.txt", "conanfile.py",
    }
)
_ECOSYSTEM_BY_MANIFEST = {
    "package.json": "npm", "requirements.txt": "PyPI", "pyproject.toml": "PyPI",
    "deno.json": "Deno", "deno.jsonc": "Deno",
    "go.mod": "Go", "Cargo.toml": "crates.io", "pom.xml": "Maven", "Gemfile": "RubyGems",
    "composer.json": "Packagist", "build.gradle": "Maven", "build.gradle.kts": "Maven",
    "pubspec.lock": "Pub",
}

# Directories whose manifests are never the project's own dependencies, on top
# of the scanner-wide IGNORED_DIRS (node_modules, dist, build, .venv, ...).
EXTRA_SKIPPED_DIRS = frozenset(
    {
        "vendor", "vendors", "third_party", "third-party", "thirdparty", "Pods", "target",
        "bower_components", "site-packages", "testdata", "fixtures", "__fixtures__",
        "node_modules", "Carthage",
    }
)

# A repository with more manifest directories than this (a vendored mirror of
# hundreds of packages, a generated tree) is capped: the shallowest ones are
# kept and the cap is reported, rather than parsing thousands of manifests.
MAX_MANIFEST_DIRS = 200


def nuget_props_dir(folder: str, files: Mapping[str, Collection[str]]) -> str | None:
    """Find the closest visible central package file within this repository snapshot."""
    if not any(name.endswith(NUGET_PROJECT_SUFFIXES) for name in files.get(folder, ())):
        return None
    while True:
        if "Directory.Packages.props" in files.get(folder, ()):
            return folder
        if folder == ".":
            return None
        folder = folder.rpartition("/")[0] or "."


# PEP 751 lock files are `pylock.toml` or `pylock.<name>.toml` (`pylock.dev.toml`)
PYLOCK_NAME = re.compile(r"pylock\.(?:[^.]+\.)?toml")


def is_manifest_name(name: str) -> bool:
    return name in MANIFEST_FILENAMES or name.endswith(MANIFEST_SUFFIXES) or PYLOCK_NAME.fullmatch(name) is not None


_is_manifest_name = is_manifest_name


def _collect_named(repo_path: Path, patterns: list[str], matches) -> dict[str, set[str]]:
    """{repo-relative dir: {file names}} for every file whose name `matches`,
    skipping vendored, build, dependency and ignored paths."""
    visible = git_visible_paths(repo_path)
    found: dict[str, set[str]] = {}
    nested = [str(root) for root in _nested_git_roots(repo_path)]
    root_str = str(repo_path)
    for dirpath, dirnames, filenames in tree_walk.walk(repo_path, followlinks=False):
        rel_dir = "." if dirpath == root_str else Path(dirpath).relative_to(repo_path).as_posix()
        dirnames[:] = [
            d for d in dirnames
            if d not in IGNORED_DIRS and d not in EXTRA_SKIPPED_DIRS
            and not is_ignored(f"{rel_dir}/{d}" if rel_dir != "." else d, patterns)
            and (visible is None or visible_key(f"{rel_dir}/{d}" if rel_dir != "." else d) in visible[1])
        ]
        if any(dirpath == r or dirpath.startswith(r + os.sep) for r in nested):
            dirnames[:] = []
            continue
        for filename in filenames:
            rel = f"{rel_dir}/{filename}" if rel_dir != "." else filename
            if is_ignored(rel, patterns):
                continue
            if visible is not None and visible_key(rel) not in visible[0]:
                continue
            if matches(filename):
                found.setdefault(rel_dir, set()).add(filename)
    return found


def discover_named_files(repo_path: Path, names: frozenset[str], ignored_paths: list[str] | None = None) -> list[str]:
    """Repo-relative POSIX paths of every file called one of `names`, at any
    depth, shallowest first (same skipping rules as manifest discovery)."""
    repo_path = Path(repo_path)
    if ignored_paths is None:
        ignored_paths = load_repo_config(repo_path)["ignored_paths"]
    found = _collect_named(repo_path, list(ignored_paths), lambda name: name in names)
    paths = [name if d == "." else f"{d}/{name}" for d, files in found.items() for name in files]
    return sorted(paths, key=lambda p: (p.count("/"), p))


@lru_cache(maxsize=32)
def _discover(repo_path: Path, ignored_key: tuple[str, ...], project_only: bool = False) -> dict:
    found = _collect_named(repo_path, list(ignored_key), _is_manifest_name)
    if project_only:  # before the cap, so sample folders cannot use it up
        from aletheore.scanner.detect import _is_non_project_dir

        found = {d: names for d, names in found.items() if d == "." or not _is_non_project_dir(d)}
    dirs = sorted(found, key=lambda d: ((0, "") if d == "." else (1 + d.count("/"), d)))
    total = len(dirs)
    truncated = total > MAX_MANIFEST_DIRS
    if truncated:
        dirs = dirs[:MAX_MANIFEST_DIRS]
    return {
        "dirs": dirs,
        "files": {d: sorted(found[d]) for d in dirs},
        "total": total,
        "truncated": truncated,
    }


def discover_manifests(repo_path: Path, ignored_paths: list[str] | None = None, project_only: bool = False) -> dict:
    """{"dirs": [repo-relative dir, "." for the root, shallowest first],
    "files": {dir: [manifest file names]}, "total": int, "truncated": bool}.

    `ignored_paths` defaults to the repository's own .aletheore.json setting.
    """
    repo_path = Path(repo_path)
    if ignored_paths is None:
        ignored_paths = load_repo_config(repo_path)["ignored_paths"]
    return _discover(repo_path, tuple(ignored_paths), project_only)


def manifest_dir_paths(repo_path: Path, ignored_paths: list[str] | None = None) -> list[tuple[str, Path]]:
    """[(relative dir, absolute dir)] with the repository root always first, even
    when it holds no manifest (the existing root-level behaviour is unchanged)."""
    repo_path = Path(repo_path)
    dirs = list(discover_manifests(repo_path, ignored_paths)["dirs"])
    if "." not in dirs:
        dirs.insert(0, ".")
    return [(d, repo_path if d == "." else repo_path / d) for d in dirs]


def clear_manifest_cache() -> None:
    _discover.cache_clear()


def manifest_ecosystems(file_names: list[str]) -> list[str]:
    seen: list[str] = []
    for name in file_names:
        eco = _ECOSYSTEM_BY_MANIFEST.get(name)
        if eco is None and name.endswith(NUGET_PROJECT_SUFFIXES):
            eco = "NuGet"
        if eco is None and name.endswith(".gemspec"):
            eco = "RubyGems"
        if eco and eco not in seen:
            seen.append(eco)
    return seen


def is_project_manifest(name: str) -> bool:
    return name in _PROJECT_MANIFESTS or name.endswith(MANIFEST_SUFFIXES)


def is_dependency_file(path: Path) -> bool:
    """A file the dependency checks read versions from: any manifest or lock file, and the files a requirements.txt
    includes, which have no fixed name (requirements/base.txt, requirements-dev.txt)."""
    name = path.name
    return (
        _is_manifest_name(name)
        or name in ("Project.toml", "gleam.toml", "libs.versions.toml")
        or name.endswith(".lockfile")
        or (name.endswith(".txt") and ("requirements" in name or path.parent.name == "requirements"))
    )
