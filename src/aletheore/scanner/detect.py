import json
import logging
import os
import re
import stat
import sys
import tomllib
from functools import lru_cache
from pathlib import Path

import yaml

from aletheore import safe_yaml, tree_walk
from aletheore.safe_io import (
    decode_requirements, dict_or_empty, list_or_empty, mapped_or_read, read_bytes_or_none, read_text_lenient,
)
from aletheore.repo_config import is_ignored
from aletheore.source_io import MAX_SOURCE_FILE_BYTES

logger = logging.getLogger(__name__)
MAX_CONFIG_FILE_BYTES = MAX_SOURCE_FILE_BYTES

# libyaml's C loader when PyYAML was built with it (same safe constructors,
# several times faster on big YAML), pure-Python SafeLoader otherwise.
_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".aletheore",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".cache",
    "dist", "build", "out", "release", ".next", "coverage", "htmlcov",
    # Repowise's own index/cache directory - no .git of its own (so the
    # nested-git-worktree detector below never catches it), gitignored by
    # convention, never project source.
    ".repowise",
    # .NET's intermediate build directory - confirmed by a real `dotnet build`:
    # it fills this with auto-generated .cs files (assembly attributes, etc.)
    # that would otherwise get scanned as real source. Not adding "bin" (.NET's
    # other build-output dir) alongside it - unlike "obj", "bin" is also a
    # legitimate source directory in other ecosystems (e.g. a Ruby gem's own
    # executable scripts), so excluding it globally risks hiding real source
    # more than the noise it would remove here.
    "obj",
    # Claude Code's own config/scratch directory - can hold a full git
    # worktree checkout under .claude/worktrees/<name>/ (a real duplicate of
    # this repo's own source tree, at a possibly-older commit). Confirmed via
    # a real self-scan of this repo: an active worktree there duplicated
    # every module path under github-app/ and src/, which corrupted import
    # resolution enough that real, actively-imported files (webhook
    # handlers, API routers) were misreported as dead code. Always
    # gitignored by convention, never project source.
    ".claude",
    # The project's own top-level worktree container (`git worktree add
    # .worktrees/<name>`) - every entry under it is a separate working tree,
    # never this repo's own source. _nested_git_roots below only catches a
    # worktree by finding its `.git` file, which misses one whose git link
    # was removed but whose checked-out files were left behind (confirmed on
    # this project's own repo: .worktrees/review-740 has no .git entry at
    # all - a real scan picked up its orphaned copy of every module and
    # duplicated jobs.py's own imported_by list from 12 real entries to 255).
    # Name-based exclusion, same as .claude above, closes that gap outright
    # instead of trying to detect "an orphaned worktree remnant" generically.
    ".worktrees",
}

FRAMEWORK_MARKERS_PY = {
    "fastapi": "fastapi",
    "flask": "flask",
    "django": "django",
    "uvicorn": "uvicorn",
    "starlette": "starlette",
    "sanic": "sanic",
    "tornado": "tornado",
    "litestar": "litestar",
    "aiohttp": "aiohttp",
    "quart": "quart",
    "bottle": "bottle",
    "pyramid": "pyramid",
    "streamlit": "streamlit",
}

FRAMEWORK_MARKERS_JS = {
    "react": "react",
    "vue": "vue",
    "express": "express",
    "next": "next",
    "svelte": "svelte",
    "@angular/core": "angular",
    "nuxt": "nuxt",
    "@nestjs/core": "nestjs",
    "fastify": "fastify",
    "hono": "hono",
    "koa": "koa",
    "astro": "astro",
    "solid-js": "solidjs",
}

AI_PROVIDER_MARKERS_PY = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google-generativeai": "google-generativeai",
    "google-genai": "google-genai",
    "cohere": "cohere",
    "mistralai": "mistralai",
}

AI_PROVIDER_MARKERS_JS = {
    "openai": "openai",
    "@anthropic-ai/sdk": "@anthropic-ai/sdk",
    "@google/generative-ai": "@google/generative-ai",
    "@google/genai": "@google/genai",
    "@mistralai/mistralai": "@mistralai/mistralai",
    "cohere-ai": "cohere-ai",
    "groq-sdk": "groq-sdk",
}

AI_ORCHESTRATION_MARKERS_PY = {
    "langchain": "langchain",
    "llama-index": "llama-index",
    "llama_index": "llama-index",
    "crewai": "crewai",
    "autogen": "autogen",
}

AI_ORCHESTRATION_MARKERS_JS = {
    "langchain": "langchain",
    "@langchain/core": "@langchain/core",
    # the Vercel AI SDK; matched on the whole name, so "ai-sdk-foo" or "@scope/ai" are not it
    "ai": "ai",
}

AI_VECTOR_STORE_MARKERS_PY = {
    "pinecone-client": "pinecone",
    "pinecone": "pinecone",
    "chromadb": "chromadb",
    "weaviate-client": "weaviate",
    "qdrant-client": "qdrant",
    "faiss-cpu": "faiss",
}

AI_VECTOR_STORE_MARKERS_JS = {
    "@pinecone-database/pinecone": "@pinecone-database/pinecone",
    "chromadb": "chromadb",
}

AI_LOCAL_INFERENCE_MARKERS_PY = {
    "transformers": "transformers",
    "ollama": "ollama",
    "llama-cpp-python": "llama-cpp-python",
    "vllm": "vllm",
}

AI_LOCAL_INFERENCE_MARKERS_JS = {
    "ollama": "ollama",
}

AI_MCP_MARKERS_PY = {
    "mcp": "mcp",
}

AI_MCP_MARKERS_JS = {
    "@modelcontextprotocol/sdk": "@modelcontextprotocol/sdk",
}

DB_ORM_MARKERS_PY = {
    "sqlalchemy": "sqlalchemy",
    "django": "django-orm",
    "peewee": "peewee",
    "tortoise-orm": "tortoise-orm",
    "mongoengine": "mongoengine",
}

DB_ORM_MARKERS_JS = {
    "prisma": "prisma",
    "@prisma/client": "prisma",
    "typeorm": "typeorm",
    "sequelize": "sequelize",
    "mongoose": "mongoose",
    "knex": "knex",
}

# "migration" (singular) is Flyway's own documented default convention
# (`src/main/resources/db/migration`, `V<version>__<description>.sql`) -
# confirmed on a real repo (killbill, a Java billing platform): without
# it, a Flyway-based project's migration directory was never detected at
# all, so detect_database's migration_directories came back empty and
# schema_map.extract_schema was never even invoked with the right path -
# not a parsing gap, the feature silently produced nothing for the whole
# project.
MIGRATION_DIR_NAME_MARKERS = ("migrations", "migration")

SCHEMA_FILE_MARKERS = (
    "prisma/schema.prisma",
    "db/schema.rb",
    "db/structure.sql",
)

COMPOSE_FILE_NAMES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")

K8S_KIND_MARKERS = {
    "Deployment",
    "Service",
    "Ingress",
    "ConfigMap",
    "Secret",
    "StatefulSet",
    "DaemonSet",
    "Job",
    "CronJob",
    "Namespace",
    "PersistentVolumeClaim",
}

YAML_EXTENSIONS = (".yaml", ".yml")

# .env.dist is Symfony's own canonical convention (PHP is one of the 12
# languages this scanner otherwise fully supports) - real, common enough
# that its absence here was a silent, whole-ecosystem blind spot, the
# same "one ecosystem quietly unhandled while its siblings work" shape
# already found for Gin route groups and repo license detection.
ENV_FILE_MARKERS = (".env.example", ".env.sample", ".env.template", "env.example", ".env.dist")

# Literal environment-variable reads that can be extracted without evaluating
# repository code. These patterns intentionally cover only named environment
# lookups (not dynamic keys), so the result remains a deterministic hint.
_ENV_NAME = r"([A-Z_][A-Z0-9_]*)"
_ENV_QUOTED = rf"[\"']{_ENV_NAME}[\"']"
_NODE_ENV_READ_PATTERN = re.compile(rf"\bprocess\.env\s*(?:\.\s*{_ENV_NAME}|\[\s*{_ENV_QUOTED})")
_ENV_READ_PATTERNS = {
    ".py": re.compile(rf"\bos\.getenv\s*\(\s*{_ENV_QUOTED}|\bos\.environ\s*(?:\.get\s*\(\s*|\[\s*){_ENV_QUOTED}"),
    ".js": _NODE_ENV_READ_PATTERN,
    ".jsx": _NODE_ENV_READ_PATTERN,
    ".mjs": _NODE_ENV_READ_PATTERN,
    ".cjs": _NODE_ENV_READ_PATTERN,
    ".ts": _NODE_ENV_READ_PATTERN,
    ".tsx": _NODE_ENV_READ_PATTERN,
    ".mts": _NODE_ENV_READ_PATTERN,
    ".cts": _NODE_ENV_READ_PATTERN,
    ".go": re.compile(rf"\bos\.Getenv\s*\(\s*{_ENV_QUOTED}"),
    ".rs": re.compile(rf"\b(?:env::var|option_env!)\s*\(\s*{_ENV_QUOTED}"),
    ".java": re.compile(rf"\bSystem\.getenv\s*\(\s*{_ENV_QUOTED}"),
    ".kt": re.compile(rf"\bSystem\.getenv\s*\(\s*{_ENV_QUOTED}"),
    ".rb": re.compile(rf"\bENV\s*(?:\[\s*{_ENV_QUOTED}|\.fetch\s*\(\s*{_ENV_QUOTED})"),
    ".php": re.compile(rf"\bgetenv\s*\(\s*{_ENV_QUOTED}|\$_ENV\s*\[\s*{_ENV_QUOTED}"),
    ".c": re.compile(rf"\bgetenv\s*\(\s*{_ENV_QUOTED}"),
    ".h": re.compile(rf"\bgetenv\s*\(\s*{_ENV_QUOTED}"),
    ".cc": re.compile(rf"\bgetenv\s*\(\s*{_ENV_QUOTED}"),
    ".cpp": re.compile(rf"\bgetenv\s*\(\s*{_ENV_QUOTED}"),
    ".cxx": re.compile(rf"\bgetenv\s*\(\s*{_ENV_QUOTED}"),
    ".cs": re.compile(rf"\bEnvironment\.GetEnvironmentVariable\s*\(\s*{_ENV_QUOTED}"),
    ".swift": re.compile(rf"\bProcessInfo\.processInfo\.environment\s*\[\s*{_ENV_QUOTED}"),
}
_ENV_READ_BYTES_PATTERNS = {
    suffix: re.compile(pattern.pattern.encode("ascii"), pattern.flags & ~re.UNICODE)
    for suffix, pattern in _ENV_READ_PATTERNS.items()
}
_ENV_DECLARATION_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_ENV_ASSIGNMENT = re.compile(r"^\s*(?:-\s*)?([A-Z_][A-Z0-9_]*)\s*(?::|=|$)")
_DOCKER_ENV_DECLARATION = re.compile(r"^\s*(?:ENV|ARG)\s+([A-Za-z_][A-Za-z0-9_]*)\b", re.IGNORECASE)
_TERRAFORM_ENV_DECLARATION = re.compile(r'^\s*variable\s+["\']([A-Z_][A-Z0-9_]*)["\']')

BUILD_TOOL_MARKERS = {
    "Dockerfile": "docker",
    "docker-compose.yml": "docker-compose",
    "Makefile": "make",
    "webpack.config.js": "webpack",
    "vite.config.ts": "vite",
    "vite.config.js": "vite",
}

POLICY_DOC_MARKERS = {
    "LICENSE": "license",
    "LICENSE.md": "license",
    "LICENSE.txt": "license",
    "LICENSE.rst": "license",
    "COPYING": "license",
    "COPYING.md": "license",
    "COPYING.txt": "license",
    "README.md": "readme",
    "README.rst": "readme",
    "README.txt": "readme",
    "README": "readme",
    "SECURITY.md": "security_policy",
    ".github/SECURITY.md": "security_policy",
    "docs/SECURITY.md": "security_policy",
    "PRIVACY.md": "privacy_policy",
    "PRIVACY_POLICY.md": "privacy_policy",
    "CODE_OF_CONDUCT.md": "code_of_conduct",
    ".github/CODE_OF_CONDUCT.md": "code_of_conduct",
    "docs/CODE_OF_CONDUCT.md": "code_of_conduct",
    "CONTRIBUTING.md": "contributing_guide",
    ".github/CONTRIBUTING.md": "contributing_guide",
    "docs/CONTRIBUTING.md": "contributing_guide",
    "TERMS.md": "terms_of_service",
    "TERMS_OF_SERVICE.md": "terms_of_service",
    "GOVERNANCE.md": "governance_policy",
    ".github/GOVERNANCE.md": "governance_policy",
    "docs/GOVERNANCE.md": "governance_policy",
    "docs/security": "security_policy",
    "docs/privacy": "privacy_policy",
    "docs/compliance": "compliance_docs",
    "docs/governance": "governance_policy",
}

_POLICY_DOC_DIR_MARKERS = frozenset(
    {
        "docs/security",
        "docs/privacy",
        "docs/compliance",
        "docs/governance",
    }
)


_REQUIREMENT_NAME = re.compile(r"\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)"
                               r"(?=\s*(?:$|[\[<>=!~;@(#,\\])|\s+-)")


def _requirement_name(requirement: str) -> str | None:
    """The package a requirement names, normalized as pip does (`Llama_Index[x]~=1` -> `llama-index`), or None for a
    line that names none (`-r base.txt`, `./local`)."""
    match = _REQUIREMENT_NAME.match(requirement)
    return re.sub(r"[-_.]+", "-", match.group(1)).lower() if match else None


def _iter_pip_package_lines(repo_path: Path) -> list[tuple[str, str, str]]:
    results = []

    requirements = repo_path / "requirements.txt"
    if requirements.exists():
        raw_requirements = read_bytes_or_none(requirements, max_bytes=MAX_CONFIG_FILE_BYTES)
        for line in decode_requirements(raw_requirements or b"").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            package_name = _requirement_name(line)
            if package_name:
                results.append((package_name, line, "requirements.txt"))

    pyproject = repo_path / "pyproject.toml"
    if pyproject.exists():
        try:
            data = tomllib.loads(read_text_lenient(pyproject, max_bytes=MAX_CONFIG_FILE_BYTES))
        except (tomllib.TOMLDecodeError, RecursionError):
            data = {}

        for dep in list_or_empty(dict_or_empty(data.get("project")).get("dependencies")):
            if not isinstance(dep, str):
                continue
            package_name = _requirement_name(dep)
            if package_name:
                results.append((package_name, dep, "pyproject.toml"))

        poetry = dict_or_empty(dict_or_empty(data.get("tool")).get("poetry"))
        poetry_deps = dict_or_empty(poetry.get("dependencies"))
        for name, spec in poetry_deps.items():
            if name.lower() == "python":
                continue
            version = spec.get("version", "") if isinstance(spec, dict) else spec
            results.append((_requirement_name(name) or name.lower(), f"{name} {version}".strip(), "pyproject.toml"))

    return results


def _npm_dependencies(repo_path: Path) -> dict[str, str]:
    package_json = repo_path / "package.json"
    if not package_json.exists():
        return {}
    try:
        data = json.loads(read_text_lenient(package_json, max_bytes=MAX_CONFIG_FILE_BYTES))
    except (json.JSONDecodeError, RecursionError):
        return {}
    data = dict_or_empty(data)
    return {**dict_or_empty(data.get("dependencies")), **dict_or_empty(data.get("devDependencies"))}


@lru_cache(maxsize=128)
def _nested_git_roots(repo_path: Path) -> set[Path]:
    """Directories other than repo_path itself that contain their own `.git`
    entry (file or directory) - a linked worktree (`git worktree add`) or a
    submodule checked out the classic way, and therefore a separate git
    working tree, not this repo's own source. Unlike cache/build dirs, these
    have no fixed name to add to IGNORED_DIRS - a real scan found one at
    `.claude/worktrees/<name>/`, doubling every file inside it.

    os.walk(followlinks=False) rather than Path.rglob(".git") - a symlinked
    directory shouldn't be descended into just to look for a nested repo.
    """
    repo_path = repo_path.resolve()
    roots = set()
    for dirpath, dirnames, filenames in tree_walk.walk(repo_path, followlinks=False):
        current_dir = Path(dirpath)
        # Check for .git before pruning - IGNORED_DIRS contains ".git" itself
        # (so descending into a found repo's own .git internals is skipped),
        # and pruning first would remove ".git" from dirnames before this
        # check ever sees it, silently disabling directory-style nested-clone
        # detection entirely regardless of where it sits.
        has_nested_git = ".git" in dirnames or ".git" in filenames
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        if current_dir != repo_path and has_nested_git:
            roots.add(current_dir)
            dirnames[:] = []
    return roots


# Windows and (by default) macOS file systems compare names case-insensitively
# while git records the case a file was added with, so lookups against the
# visible sets fold case on those platforms. Use visible_key() for every lookup.
_CASE_INSENSITIVE_FS = sys.platform in ("win32", "darwin")


def visible_key(rel_path: str) -> str:
    return rel_path.casefold() if _CASE_INSENSITIVE_FS else rel_path


@lru_cache(maxsize=32)
def git_visible_paths(repo_path: Path) -> tuple[frozenset[str], frozenset[str]] | None:
    """Files git itself considers part of the working tree, as (files, dirs).

    `git ls-files --cached --others --exclude-standard`: every tracked file
    (a tracked file is always included, even if a .gitignore pattern also
    matches it) plus every untracked file that no .gitignore (root, nested,
    $GIT_DIR/info/exclude or the user's global excludes file) ignores. Both
    sets are repo-relative POSIX paths; `dirs` holds every ancestor directory
    of a visible file so a walk can prune an ignored directory outright.

    None when git does not apply (not a git working tree, git missing or
    failing, or an answer that is empty for a non-empty folder): the caller
    keeps its pre-existing behaviour, only the hard-coded and
    `ignored_paths` skips. The folder is deliberately NOT parsed for
    .gitignore by hand outside git: the format has negation, anchoring and
    directory-only rules that are easy to get subtly wrong, and git is the
    one authority on them.

    Cached for the life of the process like _nested_git_roots; scan_repository
    clears both at the start of every scan.
    """
    import subprocess  # nosec B404 - runs git with a fixed argv

    from aletheore.git_exec import git_executable

    try:
        proc = subprocess.run(  # nosec B603 - absolute git path, fixed argv
            [
                git_executable(), "-c", "core.quotepath=off", "ls-files", "-z",
                "--cached", "--others", "--exclude-standard",
            ],
            cwd=repo_path,
            capture_output=True,
            timeout=120,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    files: set[str] = set()
    dirs: set[str] = set()
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        rel = visible_key(raw.decode("utf-8", errors="surrogateescape"))
        files.add(rel)
        parent = rel.rpartition("/")[0]
        while parent and parent not in dirs:
            dirs.add(parent)
            parent = parent.rpartition("/")[0]
    if not files:
        # An empty answer is either a genuinely empty tree or git not seeing
        # this folder as its own; either way filtering would hide everything.
        return None
    return frozenset(files), frozenset(dirs)


# Directory names that are build output in most repos but a real source package or module in others
# (Java's org.apache.commons.io.build, a Python `pkg/build/` subpackage, Gradle's own `buildSrc` siblings).
AMBIGUOUS_OUTPUT_DIRS = frozenset({"build", "out", "dist", "release"})
_SOURCE_TREE_PARTS = frozenset({"src", "source", "sources"})


# A directory that holds one of these is a project root, and a build/out/dist/release directory beside it is that project's own
# build output, even when a `src` directory sits somewhere above (a Python project rooted at src/ leaves src/build/lib/...).
_PROJECT_MANIFESTS = frozenset({
    "pyproject.toml", "setup.py", "setup.cfg", "package.json", "Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts",
    "CMakeLists.txt", "Makefile",
})


def is_ignored_dir_name(name: str, rel_dir: str, tracked_dirs: frozenset | None = None, rel_path: str = "", siblings=()) -> bool:
    """True when `name` (a directory directly under `rel_dir`) is skipped as non-source.

    The unambiguous names (node_modules, .git, __pycache__ ...) always are. `build`, `out`, `dist` and `release` are
    build output unless the directory is clearly source: git tracks it, or a `src`/`source`/`sources` directory is
    somewhere above it (build output is written next to the sources, never inside a source tree).
    """
    if name not in IGNORED_DIRS:
        return False
    if name not in AMBIGUOUS_OUTPUT_DIRS:
        return True
    if tracked_dirs is not None and rel_path and visible_key(rel_path) in tracked_dirs:
        return False
    if _PROJECT_MANIFESTS.intersection(siblings):
        return True  # beside a project manifest it is that project's build output, whatever is above it
    return not any(part in _SOURCE_TREE_PARTS for part in rel_dir.split("/"))


def is_go_vendor_dir(dirpath: str, name: str, siblings) -> bool:
    """True for a Go module's `vendor/` directory: `go mod vendor` writes `vendor/modules.txt` beside a `go.mod`. The directory
    holds copies of third-party modules (often whole web frameworks), not the project's own source, and parsing it dominates the
    scan time of a vendoring repository."""
    return name == "vendor" and "go.mod" in siblings and os.path.isfile(os.path.join(dirpath, "vendor", "modules.txt"))


def _iter_pruned_tree(repo_path: Path):
    """Single os.walk yielding (path, is_dir) for every file and directory
    under repo_path, pruning IGNORED_DIRS before descending.

    Replaces six independent repo_path.rglob() calls that each traversed the
    full tree then discarded IGNORED_DIRS results after the fact. Same pruning
    pattern as _iter_source_files: dirnames[:] = [d for d in dirnames if d
    not in IGNORED_DIRS], followlinks=False (a symlinked directory shouldn't
    be descended into).
    """
    for dirpath, dirnames, filenames in tree_walk.walk(repo_path, followlinks=False):
        current_dir = Path(dirpath)
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not is_go_vendor_dir(dirpath, d, filenames)]
        for filename in filenames:
            yield current_dir / filename, False
        for dirname in dirnames:
            yield current_dir / dirname, True


def _iter_source_files(repo_path: Path, ignored_paths: list[str] | None = None):
    # os.walk(followlinks=False) rather than Path.rglob("*") - a symlinked
    # directory would otherwise have its contents walked and reported on as
    # if they were part of this repo. followlinks only stops descent into
    # symlinked *directories* - a symlinked file sitting directly in a real
    # directory still needs its own symlink check below.
    #
    # String operations instead of pathlib, as in scanner/graph.py's copy:
    # one lstat per file, rel paths built from the walk, a prefix test for
    # nested repos. Same files, same (walk) order.
    nested_git_roots = [str(root) for root in _nested_git_roots(repo_path)]
    patterns = ignored_paths or []
    root_str = str(repo_path)
    sep = os.sep
    visible = git_visible_paths(repo_path)
    for dirpath, dirnames, filenames in tree_walk.walk(repo_path, followlinks=False):
        rel_dir = _rel_dir(repo_path, root_str, dirpath)
        dirnames[:] = [
            d
            for d in dirnames
            if not is_ignored_dir_name(d, rel_dir, visible[1] if visible else None, f"{rel_dir}/{d}" if rel_dir != "." else d, filenames)
            and not is_ignored(f"{rel_dir}/{d}" if rel_dir != "." else d, patterns)
            and (visible is None or visible_key(f"{rel_dir}/{d}" if rel_dir != "." else d) in visible[1])
        ]
        if any(dirpath == root or dirpath.startswith(root + sep) for root in nested_git_roots):
            dirnames[:] = []
            continue
        for filename in filenames:
            full = os.path.join(dirpath, filename)
            try:
                if not stat.S_ISREG(os.lstat(full).st_mode):
                    continue  # symlinks, dirs, sockets, fifos
            except OSError:
                continue
            rel_path = f"{rel_dir}/{filename}" if rel_dir != "." else filename
            if is_ignored(rel_path, patterns):
                continue
            if visible is not None and visible_key(rel_path) not in visible[0]:
                continue  # ignored by a .gitignore (and not tracked)
            yield Path(full)


def _rel_dir(repo_path: Path, root_str: str, dirpath: str) -> str:
    """os.walk dirpath -> repo-relative posix dir ("." for the root),
    matching Path(dirpath).relative_to(repo_path).as_posix()."""
    if dirpath == root_str:
        return "."
    if dirpath.startswith(root_str + os.sep):
        return dirpath[len(root_str) + 1:].replace(os.sep, "/")
    return Path(dirpath).relative_to(repo_path).as_posix()


def _count_lines(data: bytes) -> int:
    """Same count as iterating the file in text mode (universal newlines:
    \n, \r\n and a lone \r each end a line; a final unterminated line counts),
    without decoding it - decoding every source file line by line was most of
    detect_languages' time on large repos (~25s on the Linux kernel)."""
    lines = data.count(b"\n") + data.count(b"\r") - data.count(b"\r\n")
    if data and data[-1:] not in (b"\n", b"\r"):
        lines += 1
    return lines


def _count_lines_many(jobs: list[tuple[Path, str]]) -> list[int | None]:
    out: list[int | None] = []
    for path, _rel in jobs:
        data = read_bytes_or_none(path, max_bytes=MAX_CONFIG_FILE_BYTES)
        out.append(_count_lines(data) if data is not None else None)
    return out


def detect_languages(repo_path: Path, ignored_paths: list[str] | None = None) -> list[dict]:
    # Local import: graph.py already imports IGNORED_DIRS from this module, so a
    # module-level import here would be circular. LANGUAGE_BY_EXTENSION is the
    # single source of truth for "which extensions we support" - this used to be
    # a second, separately-maintained mapping here that fell out of sync (missing
    # Rust/Java/Ruby/PHP/C/C++/C# entirely - confirmed on a real scan where a
    # C/C++-heavy repo reported zero C or C++ in its language summary despite
    # both being fully parsed into the module graph).
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    from aletheore.file_cache import cached_per_file, code_version

    counts: dict[str, dict] = {}
    # Absolute, so every walked path starts with this exact string: with a
    # relative "." the walk yields "sub/f" (pathlib drops the "./"), and slicing
    # off len(".") + 1 would cut real characters and collide cache keys.
    repo_path = Path(os.path.abspath(repo_path))
    root_len = len(str(repo_path)) + 1
    jobs = [
        (path, str(path)[root_len:].replace(os.sep, "/"))
        for path in _iter_source_files(repo_path, ignored_paths)
        if path.suffix in LANGUAGE_BY_EXTENSION
    ]
    # Unchanged files reuse their line count from the last scan (file_cache.py).
    line_counts = cached_per_file(repo_path, "loc", code_version(__file__), jobs, _count_lines_many)
    for (path, _rel), lines in zip(jobs, line_counts):
        language = LANGUAGE_BY_EXTENSION[path.suffix][0]
        entry = counts.setdefault(language, {"name": language, "file_count": 0, "loc": 0})
        entry["file_count"] += 1
        if lines is not None:
            entry["loc"] += lines
    # counts preserves _iter_source_files' filesystem-walk order, which is
    # filesystem-dependent (APFS vs ext4 give different orders for the same
    # repo) - sorted here for the same reason the other detectors below are.
    return sorted(counts.values(), key=lambda entry: entry["name"])


def _project_dependency_lines(repo_path: Path) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]]]:
    """(pip, npm) dependencies of the root and of every package below it, as (name, line, manifest path), root first and then
    shallowest first. Manifests under docs/, examples/, tests/ and similar folders are left out: what a sample app uses is not
    what the project uses. Vendored, build and ignored folders are skipped as in the dependency checks."""
    from aletheore.manifests import discover_manifests

    pip_lines: list[tuple[str, str, str]] = []
    npm_lines: list[tuple[str, str, str]] = []
    found = discover_manifests(repo_path, project_only=True)
    for rel_dir in found["dirs"] if "." in found["dirs"] else [".", *found["dirs"]]:
        directory = repo_path if rel_dir == "." else repo_path / rel_dir
        # below the root, read only the files discovery kept: an ignored one beside them stays ignored
        names = None if rel_dir == "." else set(found["files"][rel_dir])
        prefix = "" if rel_dir == "." else f"{rel_dir}/"
        pip_lines += [(name, line, prefix + source) for name, line, source in _iter_pip_package_lines(directory)
                      if names is None or source in names]
        npm_lines += [(name.lower(), f"{name}@{version}", f"{prefix}package.json")
                      for name, version in _npm_dependencies(directory).items()
                      if names is None or "package.json" in names]
    return pip_lines, npm_lines


def _match_dependency_markers(
    pip_markers: dict[str, str],
    js_markers: dict[str, str],
    pip_lines: list[tuple[str, str, str]],
    npm_lines: list[tuple[str, str, str]],
) -> list[dict]:
    """Every match in a root manifest, and one per name for the packages below it: a workspace of fifty React
    packages says "react" once."""
    matches: list[dict] = []
    seen: set[str] = set()
    found = [(markers.get(package_name), line, source)
             for markers, lines in ((pip_markers, pip_lines), (js_markers, npm_lines))
             for package_name, line, source in lines]
    # by depth across both ecosystems, so the shallowest manifest naming something is the one reported
    for name, line, source in sorted(found, key=lambda f: f[2].count("/")):
        if name is None or ("/" in source and name in seen):
            continue
        seen.add(name)
        matches.append({"name": name, "evidence": f"{source}:{line}"})
    return matches


def detect_frameworks(repo_path: Path) -> list[dict]:
    return _match_dependency_markers(FRAMEWORK_MARKERS_PY, FRAMEWORK_MARKERS_JS, *_project_dependency_lines(repo_path))


def detect_ai_usage(repo_path: Path) -> dict:
    pip_lines, npm_lines = _project_dependency_lines(repo_path)

    return {
        "providers": _match_dependency_markers(
            AI_PROVIDER_MARKERS_PY, AI_PROVIDER_MARKERS_JS, pip_lines, npm_lines
        ),
        "orchestration": _match_dependency_markers(
            AI_ORCHESTRATION_MARKERS_PY, AI_ORCHESTRATION_MARKERS_JS, pip_lines, npm_lines
        ),
        "vector_stores": _match_dependency_markers(
            AI_VECTOR_STORE_MARKERS_PY, AI_VECTOR_STORE_MARKERS_JS, pip_lines, npm_lines
        ),
        "local_inference": _match_dependency_markers(
            AI_LOCAL_INFERENCE_MARKERS_PY, AI_LOCAL_INFERENCE_MARKERS_JS, pip_lines, npm_lines
        ),
        "mcp": _match_dependency_markers(
            AI_MCP_MARKERS_PY, AI_MCP_MARKERS_JS, pip_lines, npm_lines
        ),
    }


def detect_build_tools(repo_path: Path, pruned_tree=None) -> list[dict]:
    """Real bug this closes: every marker was checked only at repo_path
    itself (repo_path / filename), never recursively - a Dockerfile living
    in a subdirectory (services/api/Dockerfile, the ordinary layout for
    any microservices/monorepo project rather than a fringe case) was
    completely invisible, an internal inconsistency with
    _detect_docker_compose_services above, which already correctly
    searches the whole pruned tree for docker-compose.yml. Same root-only
    gap applied identically to Makefile/webpack/vite markers.

    One entry per tool name (first match in tree-walk order wins) rather
    than one per file found - preserves the prior "existence, not a full
    inventory" shape for repos with more than one Dockerfile.
    """
    if pruned_tree is None:
        pruned_tree = _iter_pruned_tree(repo_path)
    found: dict[str, str] = {}
    for path, is_dir in pruned_tree:
        if is_dir:
            continue
        tool_name = BUILD_TOOL_MARKERS.get(path.name)
        if tool_name is None or tool_name in found:
            continue
        found[tool_name] = path.relative_to(repo_path).as_posix()
    # See _detect_migration_directories for why this is sorted.
    return [{"name": name, "evidence": found[name]} for name in sorted(found)]


def detect_policy_docs(repo_path: Path) -> list[dict]:
    docs = []
    seen: set[str] = set()
    for marker, category in POLICY_DOC_MARKERS.items():
        if category in seen:
            continue
        candidate = repo_path / marker
        matched = candidate.is_dir() if marker in _POLICY_DOC_DIR_MARKERS else candidate.is_file()
        if matched:
            seen.add(category)
            docs.append({"name": category, "evidence": marker})
    return docs


def _package_name(directory: Path, file_names: list[str]) -> str | None:
    """Best-effort package/module name of the project rooted at `directory`."""
    if "package.json" in file_names:
        try:
            name = json.loads(read_text_lenient(directory / "package.json", max_bytes=MAX_CONFIG_FILE_BYTES)).get("name")
        except (json.JSONDecodeError, RecursionError, AttributeError):
            name = None
        if isinstance(name, str) and name:
            return name
    if "go.mod" in file_names:
        for line in read_text_lenient(directory / "go.mod", max_bytes=MAX_CONFIG_FILE_BYTES).splitlines():
            line = line.strip()
            if line.startswith("module "):
                return line.split(None, 1)[1].strip().strip('"')
    if "pyproject.toml" in file_names:
        try:
            data = tomllib.loads(read_text_lenient(directory / "pyproject.toml", max_bytes=MAX_CONFIG_FILE_BYTES))
        except (tomllib.TOMLDecodeError, RecursionError):
            data = {}
        name = (
            dict_or_empty(data.get("project")).get("name")
            or dict_or_empty(dict_or_empty(data.get("tool")).get("poetry")).get("name")
        )
        if isinstance(name, str) and name:
            return name
    return None


# Directories whose manifests belong to documentation, samples or test support rather
# than to a package of the project, so a docs/requirements.txt next to the root
# manifest does not make a plain repository a monorepo. Matched on any path
# segment, case-insensitively. Declared workspaces are unaffected (they are a
# monorepo by declaration).
NON_PROJECT_DIR_NAMES = frozenset(
    {
        "docs", "doc", "documentation", "examples", "example", "samples", "sample",
        "demo", "demos", "tests", "test", "__tests__", "spec", "specs", "fixtures",
        "__fixtures__", "testdata", "benchmarks", "benchmark",
    }
)


def _is_non_project_dir(rel_dir: str) -> bool:
    return any(part.lower() in NON_PROJECT_DIR_NAMES for part in rel_dir.split("/"))


def detect_monorepo(repo_path: Path) -> dict:
    """{"detected", "workspaces", ...} plus additive fields:

    `packages`: one entry per directory holding a manifest ({"path", "manifests",
    "ecosystems", "name"?}, "." for the root), `reason`, and `manifests_truncated`
    when the manifest discovery cap was hit. A repository is a monorepo when it
    declares workspaces (package.json "workspaces", pnpm/lerna/nx/Cargo/go.work)
    or holds project manifests in two or more different directories (manifests under
    docs/, examples/, tests/ and similar folders are listed in `packages` but do not
    count towards that).
    """
    from aletheore.manifests import discover_manifests, is_project_manifest, manifest_ecosystems

    workspaces: list = []
    declared = False
    package_json = repo_path / "package.json"
    if package_json.exists():
        try:
            data = json.loads(read_text_lenient(package_json, max_bytes=MAX_CONFIG_FILE_BYTES))
        except (json.JSONDecodeError, RecursionError):
            data = {}
        raw = data.get("workspaces") if isinstance(data, dict) else None
        if isinstance(raw, dict):  # yarn classic: {"packages": [...]}
            raw = raw.get("packages")
        if isinstance(raw, list) and raw:
            workspaces = list(raw)
            declared = True
    for marker in ("pnpm-workspace.yaml", "lerna.json", "nx.json", "go.work"):
        if (repo_path / marker).exists():
            declared = True

    discovery = discover_manifests(repo_path)
    packages = []
    project_dirs = 0
    for rel_dir in discovery["dirs"]:
        names = discovery["files"][rel_dir]
        directory = repo_path if rel_dir == "." else repo_path / rel_dir
        entry = {
            "path": rel_dir,
            "manifests": names,
            "ecosystems": manifest_ecosystems(names),
        }
        package_name = _package_name(directory, names)
        if package_name:
            entry["name"] = package_name
        packages.append(entry)
        if any(is_project_manifest(n) for n in names) and not _is_non_project_dir(rel_dir):
            project_dirs += 1

    multiple = project_dirs >= 2
    result = {
        "detected": declared or multiple,
        "workspaces": workspaces,
        "packages": packages,
        "reason": "workspaces" if declared else ("multiple manifests" if multiple else None),
    }
    if discovery["truncated"]:
        result["manifests_truncated"] = True
    return result


def _looks_like_alembic_versions_file(path: Path) -> bool:
    """`down_revision = ` is distinctive enough to real Alembic migration
    files (Alembic's own generator always writes it, even when None) that
    it safely tells a real "versions" directory apart from an unrelated
    one - same content-verification role Django migrations already get
    via orm_migrations.looks_like_django_migration."""
    try:
        return "down_revision" in read_text_lenient(
            path,
            encoding="utf-8",
            errors="ignore",
            max_bytes=MAX_CONFIG_FILE_BYTES,
        )
    except OSError:
        return False


def _has_drizzle_marker(directory: Path, repo_path: Path) -> bool:
    """A Drizzle output directory must have a marker in its project ancestry."""
    while True:
        if any(p.is_file() for p in directory.glob("drizzle.config.*")):
            return True
        try:
            dependencies = _npm_dependencies(directory)
        except (AttributeError, TypeError):
            dependencies = {}
        if {"drizzle-orm", "drizzle-kit"} & dependencies.keys():
            return True
        if directory == repo_path or directory.parent == directory:
            return False
        directory = directory.parent


# A Rails engine's test suite carries a small app of its own, with migrations; so do generators, as templates.
_NOT_THE_APP = frozenset({"test", "tests", "spec", "specs", "fixtures", "templates", "vendor"})


def _is_nested_rails_migrate(path: Path, repo_path: Path) -> bool:
    folders = path.relative_to(repo_path).parts
    return (len(folders) > 2 and folders[-2:] == ("db", "migrate") and _NOT_THE_APP.isdisjoint(folders)
            and any(f.suffix in (".rb", ".sql") for f in path.iterdir()))


def _detect_migration_directories(repo_path: Path, pruned_tree=None) -> list[dict]:
    results: list[dict] = []
    # Materialized to a list (not left as a generator) even when the
    # caller passes nothing - this function now walks it twice (once for
    # the plain name markers, once below for "versions"), and a generator
    # would be silently exhausted after the first pass.
    pruned_tree = list(pruned_tree) if pruned_tree is not None else list(_iter_pruned_tree(repo_path))
    for path, is_dir in pruned_tree:
        if not is_dir:
            continue
        if path.name.lower() not in MIGRATION_DIR_NAME_MARKERS:
            continue
        file_count = sum(
            1
            for f in path.iterdir()
            if f.is_file()
            and f.suffix.lower() in (".py", ".sql", ".js", ".ts", ".rb", ".php", ".cs")
        )
        results.append(
            {"path": path.relative_to(repo_path).as_posix(), "file_count": file_count}
        )

    # Drizzle Kit's default output is named "drizzle", which by itself is
    # too generic. Require a configuration file or dependency in the same
    # project (or an ancestor) before treating it as SQL migrations.
    for path, is_dir in pruned_tree:
        if not is_dir or path.name != "drizzle" or not _has_drizzle_marker(path.parent, repo_path):
            continue
        file_count = sum(1 for f in path.iterdir() if f.is_file() and f.suffix == ".sql")
        results.append({"path": path.relative_to(repo_path).as_posix(), "file_count": file_count})
    # Alembic's own generator names the migrations directory "alembic" by
    # default, but real projects very commonly rename it - Apache Superset
    # (a large, well-known real repo) uses migrations/versions, not
    # alembic/versions; hardcoding the default alone missed it entirely,
    # confirmed directly. "versions" is genuinely Alembic's fixed
    # subdirectory name regardless of what its parent is called, so any
    # directory literally named "versions" is a candidate - content-
    # verified (at least one .py file has a real `down_revision =`
    # assignment, distinctive enough to Alembic that an unrelated
    # "versions" directory for something else won't false-positive) before
    # being reported, since "versions" alone is a more generic name than
    # "migrations"/"migration" and isn't paired with content-sniffing
    # anywhere else in this function.
    for path, is_dir in pruned_tree:
        if not is_dir or path.name != "versions":
            continue
        py_files = [f for f in path.iterdir() if f.is_file() and f.suffix == ".py"]
        if not any(_looks_like_alembic_versions_file(f) for f in py_files):
            continue
        results.append(
            {"path": path.relative_to(repo_path).as_posix(), "file_count": len(py_files)}
        )

    rails_migrate = repo_path / "db" / "migrate"
    if rails_migrate.is_dir():
        file_count = sum(1 for f in rails_migrate.iterdir() if f.is_file() and f.suffix == ".rb")
        results.append({"path": "db/migrate", "file_count": file_count})

    for path, is_dir in pruned_tree:
        if is_dir and _is_nested_rails_migrate(path, repo_path):
            file_count = sum(1 for f in path.iterdir() if f.is_file() and f.suffix == ".rb")
            results.append({"path": path.relative_to(repo_path).as_posix(), "file_count": file_count})

    # rglob traversal order is filesystem-dependent (APFS vs ext4 can order
    # the same directory's entries differently) - sorted here so the same
    # repo produces the same evidence bytes regardless of what it's scanned
    # on.
    results.sort(key=lambda entry: entry["path"])
    return results


def _detect_schema_files(repo_path: Path) -> list[str]:
    return [marker for marker in SCHEMA_FILE_MARKERS if (repo_path / marker).exists()]


def _detect_docker_compose_services(repo_path: Path, pruned_tree=None) -> list[dict]:
    # Compose files commonly live under one app inside a larger repository.
    results: list[dict] = []
    if pruned_tree is None:
        pruned_tree = _iter_pruned_tree(repo_path)
    for path, is_dir in pruned_tree:
        if is_dir:
            continue
        if path.name not in COMPOSE_FILE_NAMES:
            continue
        try:
            data = safe_yaml.safe_load(read_text_lenient(path, max_bytes=MAX_CONFIG_FILE_BYTES))
        except RecursionError as exc:
            logger.warning("Skipped YAML file %s: nesting exceeded parser limit (%s)", path, type(exc).__name__)
            continue
        except yaml.YAMLError as exc:
            logger.warning("Skipped malformed YAML file %s: %s", path, type(exc).__name__)
            continue
        if not isinstance(data, dict):
            continue
        services = list(dict_or_empty(data.get("services")).keys())
        if services:
            results.append(
                {"file": path.relative_to(repo_path).as_posix(), "services": services}
            )
    # See _detect_migration_directories for why this is sorted.
    results.sort(key=lambda entry: entry["file"])
    return results


def _detect_kubernetes_manifests(repo_path: Path, pruned_tree=None) -> list[str]:
    results: list[str] = []
    if pruned_tree is None:
        pruned_tree = _iter_pruned_tree(repo_path)
    for path, is_dir in pruned_tree:
        if is_dir:
            continue
        if path.suffix not in YAML_EXTENSIONS:
            continue
        text = read_text_lenient(path, max_bytes=MAX_CONFIG_FILE_BYTES)
        # A manifest needs both keys, so skip parsing any YAML that can't be
        # one: on the Linux kernel this skipped thousands of devicetree
        # bindings that were each fully parsed for nothing.
        if "apiVersion" not in text or "kind" not in text:
            continue
        try:
            docs = safe_yaml.safe_load_all(text, Loader=_YAML_SAFE_LOADER)
        except RecursionError as exc:
            logger.warning("Skipped YAML file %s: nesting exceeded parser limit (%s)", path, type(exc).__name__)
            continue
        except yaml.YAMLError as exc:
            logger.warning("Skipped malformed YAML file %s: %s", path, type(exc).__name__)
            continue
        for doc in docs:
            if (
                isinstance(doc, dict)
                and doc.get("kind") in K8S_KIND_MARKERS
                and "apiVersion" in doc
            ):
                results.append(path.relative_to(repo_path).as_posix())
                break
    # See _detect_migration_directories for why this is sorted.
    results.sort()
    return results


def _detect_terraform_files(repo_path: Path, pruned_tree=None) -> list[str]:
    results: list[str] = []
    if pruned_tree is None:
        pruned_tree = _iter_pruned_tree(repo_path)
    for path, is_dir in pruned_tree:
        if is_dir:
            continue
        if path.suffix != ".tf":
            continue
        results.append(path.relative_to(repo_path).as_posix())
    # See _detect_migration_directories for why this is sorted.
    results.sort()
    return results


def _detect_helm_charts(repo_path: Path, pruned_tree=None) -> list[str]:
    results: list[str] = []
    if pruned_tree is None:
        pruned_tree = _iter_pruned_tree(repo_path)
    for path, is_dir in pruned_tree:
        if is_dir:
            continue
        if path.name != "Chart.yaml":
            continue
        results.append(path.relative_to(repo_path).as_posix())
    # See _detect_migration_directories for why this is sorted.
    results.sort()
    return results


def _detect_declared_env_vars(repo_path: Path, pruned_tree=None) -> list[dict]:
    results: list[dict] = []
    if pruned_tree is None:
        pruned_tree = _iter_pruned_tree(repo_path)
    for path, is_dir in pruned_tree:
        if is_dir:
            continue
        is_env_file = path.name in ENV_FILE_MARKERS
        is_dockerfile = path.name == "Dockerfile" or path.name.startswith("Dockerfile.")
        rel_path = path.relative_to(repo_path).as_posix()
        is_deploy_yaml = (
            path.suffix.lower() in {".yaml", ".yml"}
            and (
                ".github/workflows/" in f"/{rel_path}"
                or path.name.startswith(("docker-compose", "compose."))
            )
        )
        is_terraform = path.suffix.lower() == ".tf"
        is_documentation = path.suffix.lower() in {".md", ".mdx", ".rst"}
        if not any((is_env_file, is_dockerfile, is_deploy_yaml, is_terraform, is_documentation)):
            continue
        source = rel_path
        names: list[str] = []
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                continue
            with path.open("r", encoding="utf-8", errors="ignore", newline=None) as lines:
                if is_env_file:
                    for line in lines:
                        stripped = line.strip()
                        if not stripped or stripped.startswith("#"):
                            continue
                        name = stripped.split("=", 1)[0].strip()
                        if name.startswith("export "):  # dotenv files may be written to be sourced by a shell
                            name = name[len("export "):].strip()
                        if name and all(c.isalnum() or c == "_" for c in name):
                            names.append(name)
                elif is_dockerfile:
                    names.extend(
                        match.group(1) for line in lines
                        if (match := _DOCKER_ENV_DECLARATION.match(line))
                    )
                elif is_terraform:
                    names.extend(
                        match.group(1) for line in lines
                        if (match := _TERRAFORM_ENV_DECLARATION.match(line))
                    )
                elif is_documentation:
                    in_code_block = False
                    for line in lines:
                        if line.lstrip().startswith(("```", "~~~")):
                            in_code_block = not in_code_block
                            continue
                        if in_code_block and (match := _ENV_ASSIGNMENT.match(line)):
                            names.append(match.group(1))
                else:
                    env_indent: int | None = None
                    for line in lines:
                        stripped = line.strip()
                        if not stripped or stripped.startswith("#"):
                            continue
                        indent = len(line) - len(line.lstrip())
                        if re.match(r"^(?:environment|env|env_vars|envVariables)\s*:\s*(?:#.*)?$", stripped):
                            env_indent = indent
                            continue
                        if env_indent is not None and indent <= env_indent:
                            env_indent = None
                        if env_indent is not None and (match := _ENV_ASSIGNMENT.match(line)):
                            names.append(match.group(1))
                        # Kubernetes-style list entries put the variable name beneath
                        # `env:` rather than using it as the mapping key.
                        elif env_indent is not None and (match := re.match(r"^\s*-\s*name\s*:\s*([A-Z_][A-Z0-9_]*)\b", line)):
                            names.append(match.group(1))
        except OSError:
            continue
        results.extend({"name": name, "source": source} for name in names)
    # Stable sort by source only (not name too) - which file gets visited
    # first is what's filesystem-dependent and needs pinning down; each
    # file's own variables should stay in their original declaration order.
    # See _detect_migration_directories for the general rationale.
    results.sort(key=lambda entry: entry["source"])
    return results


def detect_database(repo_path: Path) -> dict:
    pip_lines, npm_lines = _project_dependency_lines(repo_path)
    pruned_tree = list(_iter_pruned_tree(repo_path))
    return {
        "orm_frameworks": _match_dependency_markers(
            DB_ORM_MARKERS_PY, DB_ORM_MARKERS_JS, pip_lines, npm_lines
        ),
        "migration_directories": _detect_migration_directories(repo_path, pruned_tree),
        "schema_files": _detect_schema_files(repo_path),
    }


def detect_infrastructure(repo_path: Path) -> dict:
    pruned_tree = list(_iter_pruned_tree(repo_path))
    return {
        "docker_compose_services": _detect_docker_compose_services(repo_path, pruned_tree),
        "kubernetes_manifests": _detect_kubernetes_manifests(repo_path, pruned_tree),
        "terraform_files": _detect_terraform_files(repo_path, pruned_tree),
        "helm_charts": _detect_helm_charts(repo_path, pruned_tree),
    }


def detect_environment_variables(repo_path: Path) -> dict:
    pruned_tree = list(_iter_pruned_tree(repo_path))
    declared = _detect_declared_env_vars(repo_path, pruned_tree)
    declared_names = {entry["name"] for entry in declared}
    used_by_name: dict[str, str] = {}
    for path, is_dir in pruned_tree:
        pattern = _ENV_READ_BYTES_PATTERNS.get(path.suffix.lower())
        if is_dir or pattern is None:
            continue
        try:
            # Scan whole source files so late env reads remain visible; large
            # files are mapped instead of copied into Python memory.
            if not stat.S_ISREG(path.lstat().st_mode):
                continue
            with path.open("rb") as source_file:
                if path.stat().st_size == 0:
                    continue
                with mapped_or_read(source_file) as source:
                    for match in pattern.finditer(source):
                        for group in match.groups():
                            if group:
                                used_by_name.setdefault(group.decode("ascii"), path.relative_to(repo_path).as_posix())
        except (OSError, ValueError):
            continue
    used = [{"name": name, "source": used_by_name[name]} for name in sorted(used_by_name)]
    used_names = set(used_by_name)
    return {
        "declared": declared,
        "used": used,
        "undeclared": [entry for entry in used if entry["name"] not in declared_names],
        "unused": [entry for entry in declared if entry["name"] not in used_names],
    }
