import ast
import json
import math
import re
import ssl
import time
import tomllib
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from functools import partial
from pathlib import Path
from xml.etree import ElementTree

import yaml
from tree_sitter import Node
from aletheore.manifests import NUGET_PROJECT_SUFFIXES, discover_manifests, nuget_props_dir
from aletheore.safe_io import decode_requirements, dict_or_empty, list_or_empty
from aletheore.user_paths import user_home

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL_TEMPLATE = "https://api.osv.dev/v1/vulns/{vuln_id}"
DEFAULT_TIMEOUT_SECONDS = 10
# OSV.dev answers HTTP 400 "too many queries" above this many in one request.
OSV_MAX_QUERIES_PER_BATCH = 1000

# Each advisory detail is its own blocking HTTP call, one per vuln found -
# same shape as licenses.py's per-package registry lookup, which hit the
# same 3+ minute serial wall on a repo with hundreds of pins. Bounded, not
# unbounded, so a repo with many findings stays polite to OSV.dev.
VULN_DETAIL_FETCH_CONCURRENCY = 20
# Same reasoning as LICENSE_FETCH_WALL_CLOCK_TIMEOUT_SECONDS: bounds total
# wait for one advisory fetch, not just a single blocking socket op, so one
# slow-drip response can never hang the whole check.
VULN_DETAIL_FETCH_WALL_CLOCK_TIMEOUT_SECONDS = 30

# Unlike a package's license (effectively invariant once published), new
# vulnerabilities get disclosed against already-published old versions all
# the time - a long cache here risks silently missing a newly-disclosed CVE.
# Short enough that a day of repeated scans (of this or any other repo) on
# the same machine doesn't re-pay the same OSV.dev round-trip for every one,
# without letting real staleness accumulate for long.
DEFAULT_VULNERABILITY_CACHE_PATH = user_home() / ".cache" / "aletheore" / "vulnerability-cache.json"
_VULNERABILITY_CACHE_TTL_SECONDS = 24 * 60 * 60

# Use certifi's CA bundle explicitly rather than the system default SSL context.
# On macOS, Python installed from python.org commonly has no default CA bundle
# configured (the "Install Certificates.command" step is easy to skip), which
# would otherwise make every OSV.dev call fail with CERTIFICATE_VERIFY_FAILED
# even though certifi itself is installed and correct - discovered by actually
# running this against a real repo, not by inspection.
_ssl_context: ssl.SSLContext | None = None


def _tls_context() -> ssl.SSLContext:
    """Built on first use, not at import: loading the certificate bundle took about 0.6 s on a Windows machine, and
    Shield's hooks import this module without making a request."""
    global _ssl_context
    if _ssl_context is None:
        import certifi

        _ssl_context = ssl.create_default_context(cafile=certifi.where())
    return _ssl_context


def _clean_range_version(version: str) -> str | None:
    cleaned = version.strip().lstrip("^~>=< ").strip()
    match = re.match(r"^([0-9][A-Za-z0-9_.!+*-]*)", cleaned)
    return match.group(1) if match else None


def _parse_pep508_dependency(dependency: str) -> tuple[str, str, str] | None:
    # Strip an inline comment first: the version is looked for in what is left,
    # so "requests  # was ==2.0.0" is unpinned rather than pinned to 2.0.0, and a
    # ";" inside a comment does not cut the declaration short. A comment needs
    # whitespace before its "#", which leaves the fragment of a direct URL
    # ("pkg @ https://example.com/pkg.whl#sha256=...") in place.
    dependency = re.split(r"(?<=\s)#", dependency, maxsplit=1)[0]
    dependency = dependency.split(";", 1)[0].strip()
    name_match = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[^\]]+\])?", dependency)
    # requirements.txt may list a bare URL or path instead of a package:
    # "git+https://...", "https://.../a.whl", "./local", "vendor/pkg". Its first
    # word is not a package name.
    if not name_match or dependency[name_match.end():].startswith(("+", ":", "/", "\\")):
        return None
    name = name_match.group(1).lower().replace("_", "-")
    specifiers = dependency[name_match.end():]
    version_match = re.search(r"(?:==|>=|~=)\s*([0-9][^,\s]*)", specifiers)
    # A lower bound is the most useful stable approximation for a range. Keep
    # unpinned declarations too, marker-qualified or not: downstream checks
    # can query the package as a whole instead of silently pretending the
    # dependency was absent. A prior version of this function dropped
    # unpinned dependencies that also carried an environment marker (e.g.
    # `typing_extensions; python_version < "3.10"`, an idiomatic and common
    # PEP 508 shape) - directly contradicting this comment for exactly that
    # case, and making any marker-qualified unpinned dependency invisible to
    # CVE scanning, license checking, and unused-dependency detection.
    version = version_match.group(1) if version_match else "*"
    return (name, version, "PyPI")


def _parse_python_dependency_value(name: str, value: object) -> tuple[str, str, str] | None:
    version = None
    if isinstance(value, str):
        version = value
    elif isinstance(value, dict) and isinstance(value.get("version"), str):
        version = value["version"]
    if version is None:
        return None
    cleaned = _clean_range_version(version)
    if cleaned is None:
        return None
    return (name.lower().replace("_", "-"), cleaned, "PyPI")


_MAX_REQUIREMENTS_INCLUDE_DEPTH = 5


def _extract_requirements_include(line: str) -> str | None:
    """Return the target path from a pip -r / --requirement include line, or None."""
    # Strip inline comments ("-r base.txt  # shared deps")
    body = re.split(r"\s+#", line, maxsplit=1)[0].strip()
    if body.startswith("--requirement="):
        target = body[len("--requirement="):].strip()
        return target or None
    parts = body.split(None, 1)
    if len(parts) == 2 and parts[0] in ("-r", "--requirement"):
        target = parts[1].strip()
        return target or None
    return None


def _parse_pip_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    repo_root = repo_path.resolve()
    requirements = repo_path / "requirements.txt"
    pins: list[tuple[str, str, str]] = []
    visited: set[Path] = set()

    def _read_requirements_file(req_file: Path, depth: int) -> None:
        if depth > _MAX_REQUIREMENTS_INCLUDE_DEPTH:
            return
        try:
            resolved = req_file.resolve()
            resolved.relative_to(repo_root)
        except (OSError, ValueError):
            return
        if resolved in visited or not resolved.is_file():
            return
        visited.add(resolved)
        for line in decode_requirements(resolved.read_bytes()).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            include_target = _extract_requirements_include(line)
            if include_target is not None:
                include_path = Path(include_target)
                if not include_path.is_absolute():
                    _read_requirements_file(resolved.parent / include_path, depth + 1)
                continue
            if line.startswith("-"):
                continue
            pin = _parse_pep508_dependency(line)
            if pin:
                pins.append(pin)

    if requirements.exists():
        _read_requirements_file(requirements, 0)

    pyproject = repo_path / "pyproject.toml"
    if not pyproject.exists():
        return pins
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="ignore"))
    except tomllib.TOMLDecodeError:
        return pins

    project = dict_or_empty(data.get("project"))
    tool = dict_or_empty(data.get("tool"))
    poetry = dict_or_empty(tool.get("poetry"))

    for dependency in list_or_empty(project.get("dependencies")):
        if not isinstance(dependency, str):
            continue
        pin = _parse_pep508_dependency(dependency)
        if pin:
            pins.append(pin)

    # Real gap found via audit: [project.optional-dependencies] (PEP 621
    # extras, e.g. a "test"/"dev" group) and Poetry's own
    # [tool.poetry.group.<name>.dependencies] (1.2+) / [tool.poetry.
    # dev-dependencies] (the older, pre-1.2 form of the same thing) are
    # all real, direct, first-party declared dependencies - not
    # transitive ones (see _parse_npm_direct_pins' own docstring on why
    # transitive deps are deliberately excluded; that reasoning doesn't
    # apply here) - yet none of them were read at all. This function's
    # own two real callers are dependency-vulnerability scanning and
    # license checking: a genuinely vulnerable pinned package declared
    # only under a dev/test extras group (`pytest-xdist==1.0` with a
    # real, published CVE) was invisible to CVE scanning entirely,
    # regardless of how out of date or risky it actually was.
    optional_deps = project.get("optional-dependencies", {})
    if isinstance(optional_deps, dict):
        for group in optional_deps.values():
            if not isinstance(group, list):
                continue
            for dependency in group:
                if not isinstance(dependency, str):
                    continue
                pin = _parse_pep508_dependency(dependency)
                if pin:
                    pins.append(pin)

    # PEP 735 [dependency-groups] (what `uv add --dev` writes) and uv's older
    # [tool.uv] dev-dependencies list. An {include-group = "..."} table is
    # skipped because the group it names is read on its own.
    dependency_groups = data.get("dependency-groups", {})
    groups = list(dependency_groups.values()) if isinstance(dependency_groups, dict) else []
    groups.append(dict_or_empty(tool.get("uv")).get("dev-dependencies"))
    for group in groups:
        if not isinstance(group, list):
            continue
        for dependency in group:
            if not isinstance(dependency, str):
                continue
            pin = _parse_pep508_dependency(dependency)
            if pin:
                pins.append(pin)

    poetry_deps = dict_or_empty(poetry.get("dependencies"))
    for name, value in poetry_deps.items():
        if name.lower() == "python":
            continue
        pin = _parse_python_dependency_value(name, value)
        if pin:
            pins.append(pin)

    poetry_dev_deps = dict_or_empty(poetry.get("dev-dependencies"))
    for name, value in poetry_dev_deps.items():
        if name.lower() == "python":
            continue
        pin = _parse_python_dependency_value(name, value)
        if pin:
            pins.append(pin)

    poetry_groups = poetry.get("group", {})
    if isinstance(poetry_groups, dict):
        for group_config in poetry_groups.values():
            if not isinstance(group_config, dict):
                continue
            group_deps = group_config.get("dependencies", {})
            if not isinstance(group_deps, dict):
                continue
            for name, value in group_deps.items():
                if name.lower() == "python":
                    continue
                pin = _parse_python_dependency_value(name, value)
                if pin:
                    pins.append(pin)

    return pins


_PYPI_SIMPLE_INDEXES = frozenset({"https://pypi.org/simple", "https://pypi.python.org/simple"})


def _is_pypi_lock_source(source) -> bool:
    if not isinstance(source, dict):
        return False
    registry = source.get("registry")
    if isinstance(registry, str):
        return registry.rstrip("/").lower() in _PYPI_SIMPLE_INDEXES
    # poetry.lock writes PyPI added as a named source as
    # { type = "legacy", url = "https://pypi.org/simple" }, with no registry key.
    url = source.get("url")
    if isinstance(url, str):
        return url.rstrip("/").lower() in _PYPI_SIMPLE_INDEXES
    return False


def _parse_python_lock_pins(lock_file: Path) -> list[tuple[str, str, str]]:
    # poetry.lock and uv.lock are both TOML with repeated [[package]] tables.
    try:
        data = tomllib.loads(lock_file.read_text(encoding="utf-8", errors="ignore"))
    except tomllib.TOMLDecodeError:
        return []
    packages = data.get("package", [])
    if not isinstance(packages, list):
        return []
    pins = []
    for pkg in packages:
        if not isinstance(pkg, dict):
            continue
        name, version = pkg.get("name"), pkg.get("version")
        if not isinstance(name, str) or not isinstance(version, str) or not name or not version:
            continue
        # Only PyPI packages may be queried as PyPI. poetry.lock omits the
        # source table for PyPI and writes one (type = "git", "directory",
        # "legacy", ...) for anything else; uv.lock writes
        # source = { registry = "https://pypi.org/simple" } for PyPI and
        # { git, path, directory, url, virtual, editable } or another registry
        # otherwise (including the project itself). A git package or private
        # fork looked up on PyPI by name would report advisories that do not apply.
        source = pkg.get("source")
        if source is not None and not _is_pypi_lock_source(source):
            continue
        pins.append((name.lower().replace("_", "-"), version, "PyPI"))
    return pins


# Direct references and VCS checkouts. Pipenv usually omits `version` for these,
# but a lock can set one anyway. They are not PyPI packages.
_PIPFILE_NON_INDEX_KEYS = frozenset({"git", "path", "file", "hg", "svn", "bzr"})


def _pipfile_lock_sources(data: dict) -> list[dict]:
    meta = data.get("_meta")
    if not isinstance(meta, dict):
        return []
    sources = meta.get("sources")
    if not isinstance(sources, list):
        return []
    return [source for source in sources if isinstance(source, dict)]


def _pipfile_lock_entry_is_pypi(details: dict, sources: list[dict]) -> bool:
    """True when this lock entry was resolved from PyPI.

    `index` names a source in `_meta.sources`. An entry with no index uses
    the first source. A lock with no sources is the default PyPI index.
    A private or unknown index looked up on PyPI by name would report
    advisories that do not apply, same as a non-PyPI source in poetry.lock.
    """
    if any(key in details for key in _PIPFILE_NON_INDEX_KEYS):
        return False
    index = details.get("index")
    if index is None:
        if not sources:
            return True
        return _is_pypi_lock_source(sources[0])
    if not isinstance(index, str):
        return False
    for source in sources:
        if source.get("name") == index:
            return _is_pypi_lock_source(source)
    return False


def _parse_pipfile_lock_pins(lock_file: Path) -> list[tuple[str, str, str]]:
    """Read pinned packages from Pipenv's Pipfile.lock (`default` and `develop`)."""
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    sources = _pipfile_lock_sources(data)
    pins: list[tuple[str, str, str]] = []
    for section in ("default", "develop"):
        packages = data.get(section)
        if not isinstance(packages, dict):
            continue
        for name, details in packages.items():
            if not isinstance(name, str) or not name or not isinstance(details, dict):
                continue
            if not _pipfile_lock_entry_is_pypi(details, sources):
                continue
            version = details.get("version")
            if not isinstance(version, str):
                continue
            cleaned = version.removeprefix("==").strip()
            if not cleaned:
                continue
            pins.append((name.lower().replace("_", "-"), cleaned, "PyPI"))
    return pins


def _parse_python_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    # Lockfile preferred for vulnerability scanning: it carries the resolved
    # transitive tree, where requirements.txt/pyproject.toml of a Poetry, uv,
    # or Pipenv project only declare ranges. _parse_pip_pins stays declared-only
    # since dead-code's unused-dependency check needs direct dependencies alone
    # (see _parse_npm_direct_pins).
    for lock_name, parse in (
        ("poetry.lock", _parse_python_lock_pins),
        ("uv.lock", _parse_python_lock_pins),
        ("Pipfile.lock", _parse_pipfile_lock_pins),
    ):
        lock_file = repo_path / lock_name
        if lock_file.exists():
            pins = parse(lock_file)
            if pins:
                return pins
    return _parse_pip_pins(repo_path)


def _parse_npm_direct_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    # package.json only, deliberately never package-lock.json: this is used
    # for checks that ask "is a *declared* dependency unused", where a lock
    # file's full transitive tree would be wrong - a transitive package was
    # never something your own code could import directly, so it would
    # always look "unused" and drown every real finding in noise (confirmed
    # on this repo: cspell's ~200 transitive packages, 0 of them actually
    # unused - only cspell/markdownlint-cli2/prettier are real candidates).
    package_json = repo_path / "package.json"
    if not package_json.exists():
        return []
    try:
        data = json.loads(package_json.read_text(encoding="utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    # Real package.json files hold `"dependencies": "models"` and the like (the RealWorld Hapi app does): only a mapping is a
    # dependency list, and one malformed file must not abort the whole scan.
    deps = {}
    for section in ("dependencies", "devDependencies"):
        if isinstance(data.get(section), dict):
            deps.update(data[section])
    pins = []
    for name, version in deps.items():
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        cleaned = _clean_range_version(version)
        if cleaned:
            pins.append((name, cleaned, "npm"))
    return pins


def _parse_npm_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    # package-lock.json preferred here: vulnerability scanning wants the
    # full resolved transitive tree, since a vulnerable indirect dependency
    # is still a real risk. See _parse_npm_direct_pins for the opposite
    # need (dead-code's unused-dependency check).
    package_lock = repo_path / "package-lock.json"
    if package_lock.exists():
        try:
            lock_data = json.loads(package_lock.read_text(encoding="utf-8", errors="ignore"))
        except json.JSONDecodeError:
            lock_data = {}
        lock_data = dict_or_empty(lock_data)
        pins = []
        for path, details in dict_or_empty(lock_data.get("packages")).items():
            if not isinstance(details, dict):
                continue
            # "packages/web/node_modules/lodash" is a copy npm could not hoist out of a workspace. An entry
            # without node_modules is the repository's own code: the root ("") or a workspace ("packages/web").
            if not path.startswith("node_modules/") and "/node_modules/" not in path:
                continue
            # A non-hoisted transitive dependency is keyed by its full nested
            # path ("node_modules/a/node_modules/lodash"); the package name is
            # only the segment after the LAST "node_modules/". Otherwise OSV
            # is queried with a bogus name and the vulnerable copy is invisible.
            # An alias ("old": "npm:lodash@4.17.20") is installed under the alias,
            # and npm records the real name in the entry's own "name".
            name = details.get("name") or f"/{path}".rsplit("/node_modules/", 1)[1]
            version = details.get("version")
            if not isinstance(name, str) or not isinstance(version, str):
                continue
            if name and version and not _is_npm_non_registry_source(details.get("resolved")):
                pins.append((name, version, "npm"))
        if not pins:
            # lockfileVersion 1 (npm < 7) has no "packages" map, only a nested
            # "dependencies" tree of {name: {version, dependencies: {...}}}.
            pins = _walk_npm_v1_dependencies(lock_data.get("dependencies"))
        if pins:
            return pins

    # A pnpm, Yarn, or Bun project has no package-lock.json; its own lockfile
    # holds the same resolved tree, so read that before falling back to ranges.
    for lockfile, parse in (
        ("pnpm-lock.yaml", _parse_pnpm_lock_pins),
        ("yarn.lock", _parse_yarn_lock_pins),
        ("bun.lock", _parse_bun_lock_pins),
        ("deno.lock", _parse_deno_lock_pins),
    ):
        lock_path = repo_path / lockfile
        if lock_path.exists():
            try:
                pins = parse(lock_path)
            except OSError:
                # A directory by that name or an unreadable file: same as none.
                pins = []
            if pins:
                return pins

    return _parse_npm_direct_pins(repo_path)


# A resolved registry version. Keys that point elsewhere (file:, link:,
# git or tarball URLs, workspace:) carry no version OSV could look up.
_NPM_LOCK_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+[0-9A-Za-z.+-]*$")
_PNPM_V5_KEY_RE = re.compile(r"^((?:@[^/@]+/)?[^/@]+)/([0-9][^/_]*)(?:_.*)?$")


def _split_npm_lock_spec(spec: str) -> tuple[str, str]:
    """("@scope/name", "1.2.3") from "@scope/name@1.2.3": the separator is the
    first "@" after the leading one a scoped name starts with."""
    at = spec.find("@", 1)
    if at < 0:
        return spec, ""
    return spec[:at], spec[at + 1:]


def _parse_pnpm_lock_pins(lock_path: Path) -> list[tuple[str, str, str]]:
    # Line-based on purpose: only the keys of the top-level "packages:" map
    # are needed, and a malformed file then yields nothing instead of raising.
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    in_packages = False
    for line in lock_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line and not line[0].isspace():
            in_packages = line.rstrip() == "packages:"
            continue
        if not in_packages or not line.startswith("  ") or line[2:3].isspace():
            continue
        key = line.strip()
        if not key.endswith(":"):
            continue
        # "/name@1.2.3" (lockfile v6), "name@1.2.3" (v9), quoted when scoped,
        # with an optional peer suffix: "name@1.2.3(react@18.2.0)".
        spec = key[:-1].strip("'\"").lstrip("/").split("(", 1)[0]
        # Lockfile v5: "/name/1.2.3" or "/@scope/name/1.2.3_peer@1.0.0".
        v5 = _PNPM_V5_KEY_RE.match(spec)
        name, version = v5.groups() if v5 else _split_npm_lock_spec(spec)
        if name and _NPM_LOCK_VERSION_RE.match(version) and (name, version) not in seen:
            seen.add((name, version))
            pins.append((name, version, "npm"))
    return pins


def _parse_yarn_lock_pins(lock_path: Path) -> list[tuple[str, str, str]]:
    # Yarn v1 blocks: `name@range, name@other-range:` then `  version "1.2.3"`.
    # Yarn 2+ writes `"name@npm:range":` and `  version: 1.2.3`; both are read.
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    name = version = ""

    def flush() -> None:
        if name and _NPM_LOCK_VERSION_RE.match(version) and (name, version) not in seen:
            seen.add((name, version))
            pins.append((name, version, "npm"))

    for line in lock_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if not line[0].isspace():
            flush()
            header = line.rstrip()
            name = version = ""
            if header.endswith(":"):
                spec = header[:-1].split(",", 1)[0].strip().strip("'\"")
                name, source = _split_npm_lock_spec(spec)
                if source.startswith("npm:"):
                    # An alias, "alias@npm:real@^1.0.0", resolves to "real".
                    # A bare word is an alias ("alias@npm:real") or a dist-tag
                    # ("name@npm:next"): keep the header's name unless the
                    # block's resolution line below says otherwise.
                    real, real_range = _split_npm_lock_spec(source[4:])
                    if real_range:
                        name = real
                elif not source or ":" in source or "/" in source:
                    # workspace:, file:, link:, patch:, a git or tarball URL,
                    # or "user/repo": not a registry package, whatever version
                    # its own package.json gave it.
                    name = ""
            continue
        if not name:
            continue
        # Exactly two spaces: a dependency that is itself called "version"
        # sits one level deeper, under "dependencies:".
        match = re.match(r"^ {2}version:?\s+\"?([^\"\s]+)\"?\s*$", line)
        if match:
            version = match.group(1)
            continue
        # The package the block really resolved to: Yarn 2+ writes
        # `resolution: "real@npm:1.2.3"`, Yarn v1 the registry tarball URL.
        match = re.match(r"^ {2}resolution:\s+\"?([^\"\s]+)@npm:", line) or re.match(
            r"^ {2}resolved\s+\"?[^\"\s]*?/((?:@[^/\"\s]+(?:/|%2[fF]))?[^/\"\s]+)/-/", line
        )
        if match:
            name = re.sub(r"%2[fF]", "/", match.group(1))
    flush()
    return pins


_JSONC_COMMENT_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)
_JSONC_TRAILING_COMMA_RE = re.compile(r'"(?:\\.|[^"\\])*"|,\s*([}\]])')


def _parse_bun_lock_pins(lock_path: Path) -> list[tuple[str, str, str]]:
    """Parse Bun 1.2+ text lockfile (`bun.lock`, JSONC with comments and trailing commas)."""
    text = lock_path.read_text(encoding="utf-8", errors="ignore")
    no_comments = _JSONC_COMMENT_RE.sub(
        lambda m: m.group(0) if m.group(0).startswith('"') else "", text
    )
    clean_json = _JSONC_TRAILING_COMMA_RE.sub(
        lambda m: m.group(1) if m.group(1) is not None else m.group(0), no_comments
    )
    try:
        data = json.loads(clean_json)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    packages = data.get("packages")
    if not isinstance(packages, dict):
        return []
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for details in packages.values():
        if not isinstance(details, list) or not details or not isinstance(details[0], str):
            continue
        name, version = _split_npm_lock_spec(details[0])
        if name and _NPM_LOCK_VERSION_RE.match(version) and (name, version) not in seen:
            seen.add((name, version))
            pins.append((name, version, "npm"))
    return pins


def _parse_deno_lock_pins(lock_path: Path) -> list[tuple[str, str, str]]:
    """Read npm pins from a Deno project's ``deno.lock``.

    Deno imports npm packages through ``npm:`` specifiers, and the lock file
    pins every resolved one. Lock file version 4 and later hold them in a
    top-level ``"npm"`` object; version 3 nests that object under
    ``"packages"``. JSR packages are skipped on purpose: OSV.dev has no JSR
    ecosystem to look them up in.
    """
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    npm = data.get("npm")
    if not isinstance(npm, dict):
        packages = data.get("packages")
        npm = packages.get("npm") if isinstance(packages, dict) else None
    if not isinstance(npm, dict):
        return []
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    # Keys are "name@version", the name optionally scoped ("@scope/name"),
    # with an optional peer-dependency suffix after the version
    # ("@tanstack/react-query@5.0.0_react@18.2.0").
    for spec in npm:
        name, version = _split_npm_lock_spec(spec)
        version = version.split("_", 1)[0]
        if name and _NPM_LOCK_VERSION_RE.match(version) and (name, version) not in seen:
            seen.add((name, version))
            pins.append((name, version, "npm"))
    return pins


def _is_npm_non_registry_source(resolved) -> bool:
    """True for a git checkout or local file, which carries its own package.json
    version: looking that up on npm by name would report advisories that do not apply."""
    return isinstance(resolved, str) and resolved.startswith(("git+", "git:", "file:"))


def _walk_npm_v1_dependencies(tree) -> list[tuple[str, str, str]]:
    pins: list[tuple[str, str, str]] = []
    if not isinstance(tree, dict):
        return pins
    for name, details in tree.items():
        if not isinstance(details, dict):
            continue
        version = details.get("version")
        if isinstance(version, str) and version.startswith("npm:"):
            # An alias: the version field holds "npm:real@1.2.3".
            name, version = _split_npm_lock_spec(version[len("npm:"):])
        # A git, file or tarball dependency has its URL here instead of a version.
        if name and isinstance(version, str) and _NPM_LOCK_VERSION_RE.match(version):
            pins.append((name, version, "npm"))
        pins.extend(_walk_npm_v1_dependencies(details.get("dependencies")))
    return pins


def _strip_go_mod_comments(text: str) -> str:
    """Remove // and /* */ comments, leaving quoted strings untouched.

    A comment must not be read as syntax: ``) // note`` still closes a
    block, and a trailing ``// indirect`` is not a token. A ``//`` inside
    a quoted path is part of that path, not a comment.
    """
    out: list[str] = []
    i = 0
    while i < len(text):
        char = text[i]
        if char in ('"', "`"):
            quote = char
            out.append(char)
            i += 1
            while i < len(text):
                out.append(text[i])
                if quote == '"' and text[i] == "\\" and i + 1 < len(text):
                    out.append(text[i + 1])
                    i += 2
                    continue
                i += 1
                if text[i - 1] == quote:
                    break
        elif text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            segment = text[i:] if end == -1 else text[i:end + 2]
            out.append("\n" * segment.count("\n"))
            i = len(text) if end == -1 else end + 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


_GO_MOD_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|`[^`]*`|=>|\(|\)|[^\s()]+')


def _decode_go_mod_token(token: str) -> str:
    """Decode a quoted go.mod token; bare tokens pass through unchanged."""
    if len(token) >= 2 and token[0] == token[-1] == "`":
        return token[1:-1]
    if len(token) >= 2 and token[0] == token[-1] == '"':
        try:
            # Go and Python string escapes agree for the sequences that
            # can appear in a module path or version (\\, \", \x.., \u....).
            decoded = ast.literal_eval(token)
            return decoded if isinstance(decoded, str) else token[1:-1]
        except (SyntaxError, ValueError):
            return token[1:-1]
    return token


def _go_mod_tokens(line: str) -> list[str]:
    # Tokenising (rather than splitting on literal "replace " / "=>")
    # makes spacing irrelevant: tabs, "replace(", and "a=>b" all parse.
    # "=>" attached to a quoted token still splits, since the quoted
    # alternative is tried first and stops at the closing quote.
    tokens = []
    for raw in _GO_MOD_TOKEN_RE.findall(line):
        # A bare token may still carry an attached arrow, e.g. a=>b.
        parts = raw.split("=>") if not raw.startswith(('"', "`")) else [raw]
        for index, part in enumerate(parts):
            if index:
                tokens.append("=>")
            if part:
                tokens.append(_decode_go_mod_token(part))
    return tokens


_GO_VERSION_RE = re.compile(
    r"^v(\d+)(?:\.(\d+))?(?:\.(\d+))?"
    # Prerelease/build identifiers may themselves contain hyphens
    # (v1.0.0-beta-1, and pseudo-versions such as
    # v0.0.0-20230101000000-abcdef123456); without them such a version
    # was not recognised at all and a replace to it fell through to
    # the unpinned-revision case.
    r"(-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


def _canonical_go_version(version: str) -> str:
    """Return the canonical form of a Go module version.

    Go canonicalises short versions (``v1`` and ``v1.2`` become
    ``v1.0.0`` and ``v1.2.0``), so a requirement and a replace selector
    spelled differently can still be the same version. Build metadata
    is dropped, except the meaningful ``+incompatible`` suffix, which
    is preserved. Anything that is not a recognisable version is
    returned unchanged.
    """
    match = _GO_VERSION_RE.match(version)
    if match is None:
        return version
    major, minor, patch, prerelease, build = match.groups()
    suffix = "+incompatible" if build == "+incompatible" else ""

    def component(value: str | None) -> str:
        # Keep components as strings: int() would raise ValueError on a
        # component longer than Python's int digit limit (4300 digits),
        # even though Go accepts it. Stripping leading zeroes gives the
        # same canonical form int() did.
        return (value or "0").lstrip("0") or "0"

    return (
        f"v{component(major)}.{component(minor)}.{component(patch)}"
        f"{prerelease or ''}{suffix}"
    )


def _is_go_directory_path(path: str) -> bool:
    """Whether a replace target is a local directory rather than a module.

    Go treats a replacement as a filesystem path when it begins with
    ``./``, ``../``, or ``/``; on Windows the backslash spellings
    (``.\\``, ``..\\``, a drive path such as ``C:\\local``, and UNC
    ``\\\\server\\share``) are filesystem paths too. Anything else is
    a module path, whose version may be a revision query.
    """
    return (
        path in (".", "..")
        or path.startswith(("./", "../", ".\\", "..\\", "/", "\\"))
        or (len(path) >= 2 and path[1] == ":" and path[0].isalpha())
    )


def _parse_go_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    go_mod = repo_path / "go.mod"
    if not go_mod.exists():
        return []
    pins = []
    # A replace changes the version that is actually built, so the required
    # version is not the one to check. Keyed by (module, version), where a
    # version of None means the replace applies to every version of that
    # module; a value of None means the replacement is a local directory,
    # which has no published version to check and is left out. A remote
    # replacement whose version cannot be determined statically (a branch
    # or commit revision such as "master") is kept as an unpinned "*"
    # pin instead, so it is queried without a version rather than
    # silently dropped and reported clean.
    replaces: dict[tuple[str, str | None], tuple[str, str] | None] = {}
    block: str | None = None  # "require", "replace", or None

    def record_replace(parts: list[str]) -> None:
        if "=>" not in parts:
            return
        arrow = parts.index("=>")
        old, new = parts[:arrow], parts[arrow + 1:]
        if len(old) not in (1, 2) or not new:
            return
        # `replace module v1.2.3 => ...` applies only to that
        # one version; without a version it applies to all. Both the
        # selector and the replacement are canonicalised, so `v0.1`
        # as a selector matches a `v0.1.0` requirement.
        old_version = _canonical_go_version(old[1]) if len(old) == 2 else None
        if len(new) >= 2 and _GO_VERSION_RE.match(new[1]):
            replaces[(old[0], old_version)] = (
                new[0],
                _canonical_go_version(new[1]),
            )
        elif len(new) == 1 and _is_go_directory_path(new[0]):
            # Only a directory replacement (no version) is left out: it
            # is local code with no published version to check.
            replaces[(old[0], old_version)] = None
        else:
            # A remote revision Go resolves at build time (a branch such
            # as "master", a commit, or any other non-version query) is
            # not a local replacement. Its effective version cannot be
            # determined from go.mod alone, so retain it unpinned ("*"
            # queries OSV without a version) instead of omitting it and
            # returning a clean scan for code that was never checked.
            replaces[(old[0], old_version)] = (new[0], "*")

    def record_require(parts: list[str]) -> None:
        if len(parts) >= 2 and parts[1].startswith("v"):
            pins.append((parts[0], _canonical_go_version(parts[1]), "Go"))

    text = _strip_go_mod_comments(
        go_mod.read_text(encoding="utf-8", errors="ignore")
    )
    for line in text.splitlines():
        tokens = _go_mod_tokens(line)
        if not tokens:
            continue
        if block is not None:
            if tokens[0] == ")":
                block = None
                continue
            # An entry may carry the closing paren on the same line.
            closes = tokens[-1] == ")"
            entry = tokens[:-1] if closes else tokens
            if block == "replace":
                record_replace(entry)
            else:
                record_require(entry)
            if closes:
                block = None
            continue
        if tokens[0] not in ("require", "replace"):
            continue
        directive, rest = tokens[0], tokens[1:]
        if rest[:1] == ["("]:
            block = directive
            rest = rest[1:]
            if not rest:
                continue
            closes = rest[-1] == ")"
            entry = rest[:-1] if closes else rest
            if entry:
                if directive == "replace":
                    record_replace(entry)
                else:
                    record_require(entry)
            if closes:
                block = None
        elif directive == "replace":
            record_replace(rest)
        else:
            record_require(rest)
    resolved = []
    for name, version, ecosystem in pins:
        # A version-specific replace wins over a blanket one for the module.
        key = (name, version) if (name, version) in replaces else (name, None)
        if key not in replaces:
            resolved.append((name, version, ecosystem))
            continue
        replacement = replaces[key]
        if replacement is not None:
            resolved.append((replacement[0], replacement[1], ecosystem))
    return resolved

_CRATES_IO_SOURCES = frozenset({
    "registry+https://github.com/rust-lang/crates.io-index",
    "sparse+https://index.crates.io/",
})


def _has_name_and_version(package: object) -> bool:
    """Whether a lock file's package entry can be read as a pin."""
    return isinstance(package, dict) and isinstance(package.get("name"), str) and isinstance(package.get("version"), str)


def _parse_cargo_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    cargo_lock = repo_path / "Cargo.lock"
    if cargo_lock.exists():
        try:
            data = tomllib.loads(cargo_lock.read_text(encoding="utf-8", errors="ignore"))
        except tomllib.TOMLDecodeError:
            data = {}
        packages = [pkg for pkg in list_or_empty(data.get("package")) if _has_name_and_version(pkg)]
        if packages:
            # Only crates.io packages may be queried as crates.io. Cargo writes no
            # source for the workspace's own crates and path dependencies, and
            # git+... or another registry for the rest: a private crate that shares
            # its name with a published one would get that crate's advisories.
            return [
                (pkg["name"], pkg["version"], "crates.io")
                for pkg in packages
                if isinstance(pkg.get("source"), str) and pkg["source"] in _CRATES_IO_SOURCES
            ]

    cargo_toml = repo_path / "Cargo.toml"
    if not cargo_toml.exists():
        return []
    try:
        data = tomllib.loads(cargo_toml.read_text(encoding="utf-8", errors="ignore"))
    except tomllib.TOMLDecodeError:
        return []
    pins = []
    for section in ("dependencies", "dev-dependencies"):
        for name, value in dict_or_empty(data.get(section)).items():
            version = None
            if isinstance(value, str):
                version = value
            elif isinstance(value, dict) and isinstance(value.get("version"), str):
                version = value["version"]
            if version:
                cleaned = _clean_range_version(version)
                if cleaned:
                    pins.append((name, cleaned, "crates.io"))
    return pins


def _maven_text(element: ElementTree.Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    text = element.text.strip()
    return text or None


def _maven_child(element: ElementTree.Element, tag: str) -> ElementTree.Element | None:
    return element.find(tag)


_MAVEN_POM_NAMESPACE_PREFIX = "{http://maven.apache.org/POM/4.0.0}"


def _strip_xml_namespace_prefixes(root: ElementTree.Element) -> ElementTree.Element:
    """Removes the `{uri}` prefix ElementTree attaches to every element's
    tag when a document declares a default xmlns, so a plain, unprefixed
    tag name (`dependencies/dependency`, not `m:dependencies/m:dependency`)
    matches regardless of whether the source declared one.

    Maven does not require a pom.xml to declare
    xmlns="http://maven.apache.org/POM/4.0.0" on <project> for a build to
    work, and a real, hand-written or legacy repo pom.xml commonly omits
    it - unlike the POMs Maven Central itself serves (what
    licenses.py's _fetch_maven_license reads), which always declare it.
    Every m:-prefixed lookup below silently matched nothing against such a
    file before this fix: _parse_maven_pins returned [] - indistinguishable
    from "no dependencies" - for a repo whose real pom.xml declares
    dependencies with real, potentially vulnerable versions, not a
    partial result or an error.

    Scoped to exactly the Maven POM namespace, not every `{uri}` prefix in
    the document - a pom.xml can embed foreign-namespaced elements (e.g. a
    build plugin's own `<vendor:dependencies>` config block), and
    stripping those too would make them indistinguishable from real Maven
    <dependencies>/<properties> elements, producing dependency or
    vulnerability results from content Maven itself never treats as POM
    metadata.
    """
    prefix_len = len(_MAVEN_POM_NAMESPACE_PREFIX)
    for element in root.iter():
        if isinstance(element.tag, str) and element.tag.startswith(_MAVEN_POM_NAMESPACE_PREFIX):
            element.tag = element.tag[prefix_len:]
    return root


def _maven_resolve_property(version: str | None, properties: dict[str, str]) -> str | None:
    if not version:
        return None
    value: str | None = version.strip()
    # A property may itself be defined as another property (<b>${a}</b>);
    # follow the chain, cycle-safe, instead of stopping after one hop.
    seen: set[str] = set()
    while value:
        match = re.fullmatch(r"\$\{([^}]+)\}", value)
        if not match:
            return value
        key = match.group(1)
        if key in seen:
            return None
        seen.add(key)
        value = properties.get(key)
    return None


def _swift_package_url_to_osv_name(location: str) -> str | None:
    """OSV.dev's Swift ecosystem ("SwiftURL", confirmed empirically against
    the live API - "SwiftPM" is not a valid ecosystem name there, despite
    being the more obvious guess) identifies a package by its normalized
    source URL, not a short name - e.g. "github.com/apple/swift-nio", not
    "swift-nio". Strips the scheme, an SSH user and a trailing ".git", the
    things Package.resolved's "location" field carries that OSV's own
    package.name values never do (confirmed by querying a real published
    advisory for apple/swift-nio and matching its exact "name" field).
    """
    url = location.strip()
    url, had_scheme = re.subn(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", url)
    # SSH remotes name a user, and the scp form separates the host with a colon:
    # ssh://git@github.com/apple/swift-nio, git@github.com:apple/swift-nio.
    url, had_user = re.subn(r"^[^@/]+@", "", url)
    if had_user and not had_scheme:
        url = url.replace(":", "/", 1)
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[: -len(".git")]
    return url or None


def _parse_swift_package_resolved_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    resolved = repo_path / "Package.resolved"
    if not resolved.exists():
        return []
    try:
        data = json.loads(resolved.read_text(encoding="utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return []
    # Schema v1 (older toolchains) nests pins under "object"; v2+ (current)
    # has them at the top level - confirmed against a real, current
    # Package.resolved (vapor/penny-bot, schema v3). v1 also names a pin with
    # "package" instead of "identity"; the location is what identifies it.
    data = dict_or_empty(data)
    raw_pins = data.get("pins")
    if raw_pins is None:
        raw_pins = dict_or_empty(data.get("object")).get("pins")
    pins = []
    for pin in list_or_empty(raw_pins):
        if not isinstance(pin, dict):
            continue
        location = pin.get("location") or pin.get("repositoryURL")
        version = dict_or_empty(pin.get("state")).get("version")
        # A branch/revision-pinned dependency (no released version, e.g.
        # DiscordBM tracking "main" in penny-bot's own real Package.resolved)
        # has nothing a CVE advisory's SEMVER range could ever match against
        # - skipped rather than guessed at.
        if not location or not version or not isinstance(location, str) or not isinstance(version, str):
            continue
        osv_name = _swift_package_url_to_osv_name(location)
        if osv_name:
            pins.append((osv_name, version, "SwiftURL"))
    return pins


def _parse_pubspec_lock_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    """Read registry package pins from a Dart or Flutter ``pubspec.lock``."""
    lock_file = repo_path / "pubspec.lock"
    if not lock_file.exists():
        return []
    try:
        data = yaml.safe_load(lock_file.read_text(encoding="utf-8", errors="ignore"))
    except yaml.YAMLError:
        return []
    packages = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(packages, dict):
        return []

    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for name, package in packages.items():
        if not isinstance(name, str) or not name or not isinstance(package, dict):
            continue
        source = package.get("source")
        version = package.get("version")
        description = package.get("description")
        registry_url = description.get("url") if isinstance(description, dict) else None
        if (
            not isinstance(source, str)
            or source in {"sdk", "path", "git"}
            or not isinstance(version, str)
            or not version.strip()
            or (registry_url is not None and registry_url != "https://pub.dev")
        ):
            continue
        key = (name, version)
        if key in seen:
            continue
        seen.add(key)
        # OSV Schema calls Dart's package ecosystem "Pub" and uses the
        # package name (not the manifest's directory or source URL).
        pins.append((name, version, "Pub"))
    return pins


def _parse_maven_pom(
    pom: Path,
    seen: set[Path],
    parent: tuple[str | None, dict[str, str], dict[tuple[str, str], str]] | None = None,
) -> list[tuple[str, str, str]]:
    """`parent` is the POM that lists this one as a module: its artifactId, properties
    and managed versions. A module that names it as its <parent> inherits both."""
    if not pom.exists():
        return []
    pom = pom.resolve()
    if pom in seen:
        return []
    seen.add(pom)
    try:
        root = ElementTree.fromstring(pom.read_text(encoding="utf-8", errors="ignore"))
    except ElementTree.ParseError:
        return []
    root = _strip_xml_namespace_prefixes(root)
    properties: dict[str, str] = {}
    managed_versions: dict[tuple[str, str], str] = {}
    if parent is not None and parent[0] and _maven_text(root.find("parent/artifactId")) == parent[0]:
        properties.update(parent[1])
        managed_versions.update(parent[2])
    properties.update(
        (child.tag, child.text.strip())
        for child in root.findall("properties/*")
        if child.text and child.text.strip()
    )
    management = root.find("dependencyManagement/dependencies")
    if management is not None:
        for dep in management.findall("dependency"):
            group = _maven_text(_maven_child(dep, "groupId"))
            artifact = _maven_text(_maven_child(dep, "artifactId"))
            # Resolved where it is used: a module may set the property again.
            version = _maven_text(_maven_child(dep, "version"))
            if group and artifact and version:
                managed_versions[(group, artifact)] = version

    pins = []
    dependencies = root.find("dependencies")
    if dependencies is not None:
        for dep in dependencies.findall("dependency"):
            group = _maven_text(_maven_child(dep, "groupId"))
            artifact = _maven_text(_maven_child(dep, "artifactId"))
            if not group or not artifact:
                continue
            version = _maven_resolve_property(
                _maven_text(_maven_child(dep, "version")),
                properties,
            ) or _maven_resolve_property(managed_versions.get((group, artifact)), properties)
            if version:
                pins.append((f"{group}:{artifact}", version, "Maven"))

    inherited = (_maven_text(root.find("artifactId")), properties, managed_versions)
    modules = root.find("modules")
    if modules is not None:
        for module in modules.findall("module"):
            module_name = _maven_text(module)
            if not module_name:
                continue
            pins.extend(_parse_maven_pom(pom.parent / module_name / "pom.xml", seen, inherited))
    return pins


def _parse_maven_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    return _parse_maven_pom(repo_path / "pom.xml", set())


def _parse_gemspec_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    pins = []
    for gemspec in sorted(repo_path.glob("*.gemspec")):
        for line in gemspec.read_text(encoding="utf-8", errors="ignore").splitlines():
            match = re.search(
                r"\.add_(?:runtime_)?dependency\s+['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+)['\"]",
                line,
            )
            if not match:
                continue
            cleaned = _clean_range_version(match.group(2))
            if cleaned:
                pins.append((match.group(1), cleaned, "RubyGems"))
    return pins


# Bundler reads `gems.rb` and `gems.locked` as other names for `Gemfile` and
# `Gemfile.lock`; the lock file is written the same way under either name.
_BUNDLER_LOCKFILES = ("Gemfile.lock", "gems.locked")


def _parse_gemfile_lock_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    lockfiles = [path for name in _BUNDLER_LOCKFILES if (path := repo_path / name).exists()]
    if not lockfiles:
        return _parse_gemspec_pins(repo_path)
    # A folder that holds both names (a move to gems.rb left half done, say)
    # has both read, and a gem pinned the same way in each is listed once.
    pins: list[tuple[str, str, str]] = []
    for lockfile in lockfiles:
        for pin in _parse_bundler_lockfile(lockfile):
            if pin not in pins:
                pins.append(pin)
    return pins


def _parse_bundler_lockfile(lockfile: Path) -> list[tuple[str, str, str]]:
    pins = []
    in_gem_section = False
    in_gem_specs = False
    for line in lockfile.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line == "GEM":
            in_gem_section = True
            in_gem_specs = False
            continue
        if line and not line.startswith(" "):
            in_gem_section = False
            in_gem_specs = False
            continue
        if in_gem_section and line == "  specs:":
            in_gem_specs = True
            continue
        if not in_gem_specs:
            continue
        # A precompiled gem adds its platform, "nokogiri (1.15.4-x86_64-linux)",
        # and has one line per platform. A gem version never holds a hyphen
        # itself, and one left in reads as a pre-release, older than 1.15.4.
        match = re.match(r"^ {4}(\S+) \(([^)-]+)(?:-[^)]+)?\)$", line)
        if match:
            pin = (match.group(1), match.group(2), "RubyGems")
            if pin not in pins:
                pins.append(pin)
    return pins


def _parse_composer_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    composer_lock = repo_path / "composer.lock"
    if composer_lock.exists():
        try:
            data = json.loads(composer_lock.read_text(encoding="utf-8", errors="ignore"))
        except json.JSONDecodeError:
            data = {}
        data = dict_or_empty(data)
        pins = [
            (pkg["name"], pkg["version"].lstrip("v"), "Packagist")
            # packages-dev holds the dev-only locked tree (phpunit & co.); a
            # vulnerable dev dependency is still a real finding.
            for pkg in [*list_or_empty(data.get("packages")), *list_or_empty(data.get("packages-dev"))]
            if _has_name_and_version(pkg)
        ]
        if pins:
            return pins

    composer_json = repo_path / "composer.json"
    if not composer_json.exists():
        return []
    try:
        data = json.loads(composer_json.read_text(encoding="utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return []
    pins = []
    data = dict_or_empty(data)
    for name, version in {**dict_or_empty(data.get("require")), **dict_or_empty(data.get("require-dev"))}.items():
        if name.lower() == "php" or not isinstance(version, str):
            continue
        cleaned = _clean_range_version(version)
        if cleaned:
            pins.append((name, cleaned, "Packagist"))
    return pins


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_children(element: ElementTree.Element, name: str) -> list[ElementTree.Element]:
    return [child for child in list(element) if _xml_local_name(child.tag) == name]


def _xml_descendants(element: ElementTree.Element, name: str) -> list[ElementTree.Element]:
    return [child for child in element.iter() if _xml_local_name(child.tag) == name]


def _nuget_reference_version(package: ElementTree.Element) -> str | None:
    """The version a PackageReference or PackageVersion gives itself. MSBuild reads
    item metadata from an attribute and from a child element alike, and a
    VersionOverride wins over the version set in Directory.Packages.props."""
    for name in ("VersionOverride", "Version"):
        values = [package.attrib.get(name), *(child.text for child in _xml_children(package, name))]
        for value in values:
            if value and value.strip():
                return value.strip()
    return None


def _parse_directory_package_versions(repo_path: Path) -> dict[str, str]:
    props = repo_path / "Directory.Packages.props"
    if not props.exists():
        return {}
    try:
        root = ElementTree.fromstring(props.read_text(encoding="utf-8", errors="ignore"))
    except ElementTree.ParseError:
        return {}
    versions = {}
    for package in _xml_descendants(root, "PackageVersion"):
        name = package.attrib.get("Include") or package.attrib.get("Update")
        version = _nuget_reference_version(package)
        if name and version:
            versions[name] = version
    return versions


def _parse_nuget_pins(
    repo_path: Path, *, names: list[str] | None = None, props_dir: Path | None = None
) -> list[tuple[str, str, str]]:
    """Discover projects once, or parse a single pre-filtered manifest directory."""
    if names is None:
        files = discover_manifests(repo_path)["files"]
        pins = []
        for folder, manifests in files.items():
            parent = nuget_props_dir(folder, files)
            pins.extend(_parse_nuget_pins(
                repo_path / folder, names=manifests, props_dir=repo_path / parent if parent else None
            ))
        return pins

    lock_file = repo_path / "packages.lock.json"
    if lock_file.name in names:
        try:
            data = json.loads(lock_file.read_text(encoding="utf-8", errors="ignore"))
        except json.JSONDecodeError:
            data = {}
        pins = []
        for framework_deps in dict_or_empty(dict_or_empty(data).get("dependencies")).values():
            for name, details in dict_or_empty(framework_deps).items():
                resolved = dict_or_empty(details).get("resolved")
                if resolved and isinstance(resolved, str):
                    pins.append((name, resolved, "NuGet"))
        if pins:
            return pins

    central_versions = _parse_directory_package_versions(props_dir) if props_dir is not None else {}
    pins = []
    for filename in names:
        if not filename.endswith(NUGET_PROJECT_SUFFIXES):
            continue
        project_file = repo_path / filename
        try:
            root = ElementTree.fromstring(project_file.read_text(encoding="utf-8", errors="ignore"))
        except ElementTree.ParseError:
            continue
        for package in _xml_descendants(root, "PackageReference"):
            name = package.attrib.get("Include") or package.attrib.get("Update")
            version = _nuget_reference_version(package) or central_versions.get(name)
            if name and version:
                pins.append((name, version, "NuGet"))
    return pins


_GRADLE_DEPENDENCY_CONFIGURATIONS = {
    "implementation", "api", "compileOnly", "runtimeOnly",
    "testImplementation", "testApi", "testCompileOnly", "testRuntimeOnly",
    "androidTestImplementation", "kapt", "ksp",
}

# Coordinates resolve through the same Maven Central repository Java's
# pom.xml already targets - Gradle just has two different Kotlin/Groovy
# syntaxes for declaring the same "group:artifact:version" triple. "Maven"
# here is deliberate, not a typo for a Gradle-specific ecosystem string:
# confirmed against OSV.dev's own ecosystem list, which has no separate
# "Gradle" entry - Gradle dependencies ARE Maven coordinates.
_GRADLE_ECOSYSTEM = "Maven"


def _kotlin_navigation_segments(node: Node, source: bytes) -> list[str] | None:
    """Flattens a (possibly nested) navigation_expression like
    `libs.androidx.annotation` into ["libs", "androidx", "annotation"].
    Returns None for anything that isn't a plain dotted-identifier chain
    (a method call in the middle, an indexing expression, etc.) rather
    than guessing - an unresolvable catalog reference should be skipped,
    not silently mis-resolved.
    """
    if node.type == "identifier":
        return [source[node.start_byte:node.end_byte].decode(errors="ignore")]
    if node.type != "navigation_expression":
        return None
    children = [c for c in node.children if c.type != "."]
    if len(children) != 2:
        return None
    left, right = children
    left_segments = _kotlin_navigation_segments(left, source)
    if left_segments is None or right.type != "identifier":
        return None
    return left_segments + [source[right.start_byte:right.end_byte].decode(errors="ignore")]


def _parse_gradle_version_catalog(repo_path: Path) -> dict[str, tuple[str, str, str | None]]:
    """Parses gradle/libs.versions.toml's [libraries] table into
    {dotted-accessor-key: (group, artifact, version-or-None)}, matching
    the real accessor Kotlin/Groovy code actually calls (e.g. TOML key
    "androidx-annotation" -> code accessor libs.androidx.annotation) -
    confirmed empirically against a real catalog (android/architecture-
    samples), not assumed from the Gradle docs. Every [libraries] entry
    key is hyphen-separated; the generated accessor dot-separates the
    same segments, so the accessor's segments after "libs" rejoin with
    "-" to become the lookup key back into this dict.
    version is None when the entry gives a plain "version" field pointing
    at something other than version.ref, or omits it (a BOM-managed
    dependency) - such an entry is real but not usable as an OSV.dev pin
    without a resolvable version, so callers must skip it rather than
    invent one.
    """
    catalog_path = repo_path / "gradle" / "libs.versions.toml"
    if not catalog_path.exists():
        return {}
    try:
        data = tomllib.loads(catalog_path.read_text(encoding="utf-8", errors="ignore"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}
    versions = data.get("versions", {}) or {}
    libraries = data.get("libraries", {}) or {}
    catalog: dict[str, tuple[str, str, str | None]] = {}
    for key, entry in libraries.items():
        if not isinstance(entry, dict):
            continue
        group = entry.get("group")
        artifact = entry.get("name")
        if not group or not artifact:
            # The other real libs.versions.toml shape: a bare "module"
            # string ("androidx.core:core-ktx") instead of split
            # group/name fields - both are real, seen in the wild.
            module = entry.get("module")
            if isinstance(module, str) and ":" in module:
                group, artifact = module.split(":", 1)
            else:
                continue
        version_ref = entry.get("version")
        if isinstance(version_ref, dict):
            version = versions.get(version_ref.get("ref"))
        elif isinstance(version_ref, str):
            version = version_ref
        else:
            version = None
        catalog[key.replace(".", "-")] = (group, artifact, version)
    return catalog


def _parse_gradle_kts_pins(
    build_file: Path, catalog: dict[str, tuple[str, str, str | None]]
) -> list[tuple[str, str, str]]:
    """build.gradle.kts, parsed as real Kotlin source via tree_sitter_kotlin
    (the same grammar graph.py uses) - AST-based, matching this codebase's
    standard, not a regex over Kotlin source. Two real dependency-
    declaration shapes exist and both are handled: a direct string literal
    ("group:artifact:version"), and a version-catalog accessor
    (libs.androidx.annotation) resolved against catalog. Confirmed via a
    real repo (android/architecture-samples) that the catalog form is the
    dominant one in modern Gradle projects, not a rare corner case - a
    parser that only handled string literals would resolve close to zero
    real dependencies there.
    """
    try:
        from aletheore.scanner.graph import KOTLIN_LANGUAGE
        from tree_sitter import Parser as _TSParser
    except ImportError:
        return []
    try:
        source = build_file.read_bytes()
    except OSError:
        return []
    parser = _TSParser(KOTLIN_LANGUAGE)
    tree = parser.parse(source)

    pins: list[tuple[str, str, str]] = []

    # Iterative, not recursive - same class of fix as graph.py's walk() and
    # endpoints.py's extractors: a deeply nested build.gradle.kts (long
    # chained/parenthesized expressions are valid Kotlin) can otherwise blow
    # past Python's recursion limit and crash the whole scan.
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "call_expression":
            # No field names on this grammar's call_expression at all
            # (confirmed empirically: child_by_field_name("function") and
            # ("arguments") both return None) - children are purely
            # positional: identifier, then value_arguments (when the call
            # has parenthesized args at all - a trailing-lambda-only call
            # like `get { ... }` has no value_arguments child, correctly
            # excluded here since dependency declarations always use
            # parens).
            func = node.children[0] if node.children and node.children[0].type == "identifier" else None
            if func is not None:
                name = source[func.start_byte:func.end_byte].decode(errors="ignore")
                if name in _GRADLE_DEPENDENCY_CONFIGURATIONS:
                    args = next((c for c in node.children if c.type == "value_arguments"), None)
                    if args is not None:
                        for arg in args.named_children:
                            value = arg.named_children[0] if arg.type == "value_argument" and arg.named_children else arg
                            if value.type == "string_literal":
                                content = next((c for c in value.children if c.type == "string_content"), None)
                                if content is not None:
                                    text = source[content.start_byte:content.end_byte].decode(errors="ignore")
                                    parts = text.split(":")
                                    if len(parts) == 3:
                                        pins.append((f"{parts[0]}:{parts[1]}", parts[2], _GRADLE_ECOSYSTEM))
                            else:
                                segments = _kotlin_navigation_segments(value, source)
                                if segments and segments[0] == "libs" and len(segments) > 1:
                                    key = "-".join(segments[1:])
                                    resolved = catalog.get(key)
                                    if resolved and resolved[2]:
                                        group, artifact, version = resolved
                                        pins.append((f"{group}:{artifact}", version, _GRADLE_ECOSYSTEM))
        stack.extend(reversed(node.children))

    return pins


_GRADLE_GROOVY_STRING_DEP_RE = re.compile(
    r"""\b(?:implementation|api|compileOnly|runtimeOnly|testImplementation|testApi|
    androidTestImplementation|kapt|ksp)\s*[( ]\s*['"]([^:'"]+):([^:'"]+):([^'"]+)['"]""",
    re.VERBOSE,
)


def _parse_gradle_groovy_pins(build_file: Path) -> list[tuple[str, str, str]]:
    """build.gradle (Groovy DSL) - deliberately regex-based, not a real
    parse. There is no tree-sitter-groovy grammar among this project's
    dependencies, and adding one would mean building full Groovy language
    support (a much bigger task than parsing Gradle manifests) just to
    read dependency declarations. This only catches the direct string-
    literal coordinate shape, not version-catalog accessors (Groovy's
    `libs.androidx.annotation` needs real parsing to distinguish from
    surrounding code the way the .kts AST walk above does safely) - a
    narrower, explicitly acknowledged heuristic, not full coverage.
    """
    try:
        text = build_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    pins = []
    for match in _GRADLE_GROOVY_STRING_DEP_RE.finditer(text):
        group, artifact, version = match.groups()
        pins.append((f"{group}:{artifact}", version, _GRADLE_ECOSYSTEM))
    return pins


_GRADLE_INCLUDE_RE = re.compile(
    r"""\binclude\s*\(?\s*(['"][^'"]+['"](?:\s*,\s*['"][^'"]+['"])*)"""
)

# A quoted string or a comment, whichever starts first, so a // inside a string is not a comment.
_GRADLE_STRING_OR_COMMENT_RE = re.compile(
    r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|//[^\n]*|/\*.*?\*/""", re.DOTALL
)


def _gradle_included_subprojects(repo_path: Path) -> list[str]:
    """Real subproject paths from settings.gradle(.kts)'s include(...)
    calls, e.g. include(":app") -> "app", include(":core:data") ->
    "core/data". One call may name several projects, and Groovy may leave
    out the parentheses: include ':app', ':lib' - a plain regex over the settings file text is enough
    here (unlike dependency declarations, an include(...) argument is
    always a simple string literal in practice, never a catalog
    reference), confirmed against a real multi-module repo (android/
    architecture-samples, which includes :app and :shared-test).
    """
    subprojects = []
    for name in ("settings.gradle.kts", "settings.gradle"):
        settings_file = repo_path / name
        if not settings_file.exists():
            continue
        text = settings_file.read_text(encoding="utf-8", errors="ignore")
        text = _GRADLE_STRING_OR_COMMENT_RE.sub(lambda m: m.group(1) or " ", text)
        for match in _GRADLE_INCLUDE_RE.finditer(text):
            for project in re.findall(r"""['"]([^'"]+)['"]""", match.group(1)):
                path = project.lstrip(":").replace(":", "/")
                if path:
                    subprojects.append(path)
    return subprojects


def _parse_gradle_lockfile(lock_file: Path) -> list[tuple[str, str, str]]:
    """Parse Gradle's `gradle.lockfile` (or `gradle/dependency-locks/*.lockfile`).

    Each non-comment line has the form `group:artifact:version=config1,config2`.
    Comment lines (`#`), the `empty=` sentinel, and malformed lines are skipped.
    """
    pins: list[tuple[str, str, str]] = []
    for raw in lock_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("empty=") or "=" not in line:
            continue
        coord, _ = line.split("=", 1)
        parts = coord.strip().split(":")
        if len(parts) != 3:
            continue
        group, artifact, version = (p.strip() for p in parts)
        if not group or not artifact or not version:
            continue
        pins.append((f"{group}:{artifact}", version, "Maven"))
    return pins


def _parse_gradle_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    catalog = _parse_gradle_version_catalog(repo_path)
    build_dirs = [repo_path] + [repo_path / sub for sub in _gradle_included_subprojects(repo_path)]
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for build_dir in build_dirs:
        lockfiles: list[Path] = []
        root_lockfile = build_dir / "gradle.lockfile"
        if root_lockfile.is_file():
            lockfiles.append(root_lockfile)
        dep_locks_dir = build_dir / "gradle" / "dependency-locks"
        if dep_locks_dir.is_dir():
            lockfiles.extend(sorted(p for p in dep_locks_dir.glob("*.lockfile") if p.is_file()))
        lock_pins: list[tuple[str, str, str]] = []
        for lockfile in lockfiles:
            lock_pins.extend(_parse_gradle_lockfile(lockfile))
        if lock_pins:
            for pin in lock_pins:
                if pin not in seen:
                    seen.add(pin)
                    pins.append(pin)
            continue
        for filename, is_kts in (("build.gradle.kts", True), ("build.gradle", False)):
            build_file = build_dir / filename
            if not build_file.exists():
                continue
            found = (
                _parse_gradle_kts_pins(build_file, catalog)
                if is_kts
                else _parse_gradle_groovy_pins(build_file)
            )
            for pin in found:
                if pin not in seen:
                    seen.add(pin)
                    pins.append(pin)
    return pins


_MIX_LOCK_HEX_RE = re.compile(
    r'"(?:[^"\\]|\\.)+"\s*:\s*\{\s*:hex\s*,\s*(?::"([^"]+)"|:([A-Za-z0-9_@]+))\s*,\s*"([^"]+)"'
)
# The last two strings of an entry: the repository, then the outer checksum.
_MIX_LOCK_REPO_RE = re.compile(r',\s*"([^"]*)"\s*,\s*"[^"]*"\s*\}')


def _parse_mix_lock_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    """Parse Elixir's `mix.lock` for Hex package pins.

    OSV.dev's ecosystem name for Elixir/Hex packages is `"Hex"`, confirmed
    against the live OSV API (`https://api.osv.dev/v1/query` with
    `{"package": {"name": "plug", "ecosystem": "Hex"}, "version": "1.0.0"}`).
    Handles both single-line and multi-line formatted entries; non-Hex entries
    (`{:git, ...}`, `{:path, ...}`) and malformed files are skipped.
    """
    lock_file = repo_path / "mix.lock"
    if not lock_file.exists():
        return []
    content = lock_file.read_text(encoding="utf-8", errors="ignore")
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    matches = list(_MIX_LOCK_HEX_RE.finditer(content))
    for index, match in enumerate(matches):
        # The repository is the second-to-last field of the entry. Anything but
        # "hexpm" is a private registry, which OSV's public Hex data must not be
        # asked about. Older lockfiles have no repository field and are public.
        window_end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
        repo = _MIX_LOCK_REPO_RE.search(content, match.end(), window_end)
        if repo is not None and repo.group(1) != "hexpm":
            continue
        name = (match.group(1) or match.group(2) or "").strip()
        version = match.group(3).strip()
        if not name or not version:
            continue
        pin = (name, version, "Hex")
        if pin not in seen:
            seen.add(pin)
            pins.append(pin)
    return pins


def _parse_julia_manifest_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    """Parse Julia's `Manifest.toml` for pinned package versions.

    OSV.dev's ecosystem name for Julia packages is `"Julia"`. A
    `Manifest.toml` is only a Julia manifest when a `Project.toml` sits next
    to it, so an unrelated file with the same name is not misread. Format
    2.x (`manifest_format = "2.0"`) lists packages as `[[deps.NAME]]`;
    pre-1.7 manifests list them as top-level `[[NAME]]` tables, which this
    also reads. Standard-library and path entries have no `version` key and
    are skipped.
    """
    manifest = repo_path / "Manifest.toml"
    if not manifest.exists() or not (repo_path / "Project.toml").exists():
        return []
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8", errors="ignore"))
    except tomllib.TOMLDecodeError:
        return []
    if str(data.get("manifest_format", "")).startswith("2"):
        packages = data.get("deps", {})
    else:
        # Older manifests put `[[NAME]]` at the top level next to scalar
        # metadata (`julia_version`, ...), so keep only the table arrays.
        packages = {name: entries for name, entries in data.items() if isinstance(entries, list)}
    if not isinstance(packages, dict):
        return []
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for name, entries in packages.items():
        for entry in entries if isinstance(entries, list) else [entries]:
            version = entry.get("version") if isinstance(entry, dict) else None
            if not name or not isinstance(version, str) or not version.strip():
                continue
            pin = (name, version.strip(), "Julia")
            if pin not in seen:
                seen.add(pin)
                pins.append(pin)
    return pins


def _parse_renv_lock_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    """Read CRAN package pins from an R project's ``renv.lock``.

    OSV.dev's ecosystem name for R packages from CRAN is ``"CRAN"``. Only
    packages installed from the CRAN repository are returned: GitHub, local
    and other remote sources have no CRAN version to look up, and
    Bioconductor is a separate OSV ecosystem, so those are skipped for now.
    """
    lock_file = repo_path / "renv.lock"
    if not lock_file.exists():
        return []
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return []
    packages = data.get("Packages") if isinstance(data, dict) else None
    if not isinstance(packages, dict):
        return []
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for package in packages.values():
        if not isinstance(package, dict):
            continue
        name = package.get("Package")
        version = package.get("Version")
        if (
            package.get("Source") != "Repository"
            or package.get("Repository") != "CRAN"
            or not isinstance(name, str)
            or not name
            or not isinstance(version, str)
            or not version
        ):
            continue
        pin = (name, version, "CRAN")
        if pin not in seen:
            seen.add(pin)
            pins.append(pin)
    return pins


# The `constraints:` header shares its line with the stanza's first entry.
_CABAL_FREEZE_CONSTRAINT_RE = re.compile(
    r"^\s*(?:constraints:\s*)?any\.([A-Za-z0-9][A-Za-z0-9_.-]*)\s*==\s*(\S+?)\s*,?\s*$"
)


def _parse_cabal_project_freeze_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    """Parse Haskell's `cabal.project.freeze` for Hackage pins.

    The file holds one `constraints:` stanza whose entries look like
    `any.aeson ==2.2.3.0,` (one per line, continuation lines indented). Lines
    such as `aeson -ordered-keymap` set a flag rather than a version, and
    range constraints (`any.zlib == >=0.7 && <0.8`) pin nothing exact; both
    are skipped, as are malformed lines. GHC boot packages (`base`,
    `ghc-prim`, ...) are kept: the freeze can pin a version older than the
    compiler's own, so dropping them could hide a vulnerability of exactly
    that version.

    OSV.dev's ecosystem name for Hackage packages is `"Hackage"` (the
    ecosystem list in the OSV schema).
    """
    freeze_file = repo_path / "cabal.project.freeze"
    if not freeze_file.exists():
        return []
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in freeze_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        match = _CABAL_FREEZE_CONSTRAINT_RE.match(raw)
        if match is None:
            continue
        pin = (match.group(1), match.group(2), "Hackage")
        if pin not in seen:
            seen.add(pin)
            pins.append(pin)
    return pins


_REBAR_LOCK_PKG_RE = re.compile(
    r'\{\s*pkg\s*,\s*<<"([^"\r\n]+)">>\s*,\s*<<"([^"\r\n]+)">>\s*(?:,|\})'
)


def _parse_rebar_lock_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    """Parse Erlang rebar3's `rebar.lock` for Hex package pins.

    Handles both the versioned format (`{"1.2.0", [...]}.`) and the older
    bare-list format (`[...].`). Uses the package name inside the
    `{pkg, <<"package">>, <<"version">>}` tuple rather than the application
    name, since the two can differ. Non-`pkg` entries (`{git, ...}`, etc.)
    and malformed files are skipped. OSV.dev's ecosystem name for Hex
    packages is `"Hex"`.
    """
    lock_file = repo_path / "rebar.lock"
    if not lock_file.exists():
        return []
    content = lock_file.read_text(encoding="utf-8", errors="ignore")
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for match in _REBAR_LOCK_PKG_RE.finditer(content):
        name = match.group(1).strip()
        version = match.group(2).strip()
        if not name or not version:
            continue
        pin = (name, version, "Hex")
        if pin not in seen:
            seen.add(pin)
            pins.append(pin)
    return pins


def _parse_gleam_manifest_pins(repo_path: Path) -> list[tuple[str, str, str]]:
    """Parse Gleam's `manifest.toml` for Hex package pins.

    OSV.dev's ecosystem name for Gleam/Hex packages is `"Hex"`. A
    `manifest.toml` is only a Gleam manifest when a `gleam.toml` sits next
    to it, so an unrelated file (or a Julia `Manifest.toml` on a
    case-insensitive filesystem) is not misread. Entries with
    `source = "hex"` are returned; git, local and other non-Hex sources
    are skipped.
    """
    manifest = repo_path / "manifest.toml"
    if not manifest.exists() or not (repo_path / "gleam.toml").exists():
        return []
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8", errors="ignore"))
    except tomllib.TOMLDecodeError:
        return []
    packages = data.get("packages")
    if not isinstance(packages, list):
        return []
    pins: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for entry in packages:
        if not isinstance(entry, dict) or entry.get("source") != "hex":
            continue
        name = entry.get("name")
        version = entry.get("version")
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(version, str)
            or not version.strip()
        ):
            continue
        pin = (name.strip(), version.strip(), "Hex")
        if pin not in seen:
            seen.add(pin)
            pins.append(pin)
    return pins


def _pin_parsers(nuget_parser):
    return (
        _parse_python_pins, _parse_npm_pins, _parse_go_pins, _parse_cargo_pins, _parse_maven_pins,
        _parse_gemfile_lock_pins, _parse_composer_pins, nuget_parser, _parse_gradle_pins,
        _parse_swift_package_resolved_pins, _parse_mix_lock_pins, _parse_rebar_lock_pins,
        _parse_pubspec_lock_pins,
        _parse_julia_manifest_pins,
        _parse_gleam_manifest_pins,
        _parse_renv_lock_pins,
        _parse_cabal_project_freeze_pins,
    )


def _pin_info_fields(info: dict) -> dict:
    """Additive evidence fields describing which manifests were covered."""
    fields: dict = {}
    if any(d != "." for d in info["manifest_dirs"]):
        fields["manifest_dirs"] = info["manifest_dirs"]
    if info["manifest_dirs_truncated"]:
        fields["note"] = (
            f"{info['manifest_dirs_total']} manifest directories found; only the "
            f"{len(info['manifest_dirs'])} shallowest were checked"
        )
    if info["unreadable_manifest_dirs"]:
        fields["unreadable_manifest_dirs"] = info["unreadable_manifest_dirs"]
    return fields


def directory_pins(
    directory: Path, *, names: list[str] | None = None, props_dir: Path | None = None
) -> list[tuple[str, str, str]]:
    """Parse one manifest directory. Shield supplies a flat, already filtered snapshot."""
    if names is None:
        names = sorted(path.name for path in directory.iterdir() if path.is_file())
        props_dir = directory if "Directory.Packages.props" in names else None
    nuget_parser = partial(_parse_nuget_pins, names=names, props_dir=props_dir)
    return [pin for parser in _pin_parsers(nuget_parser) for pin in parser(directory)]


def collect_pins(repo_path: Path) -> tuple[list[tuple[str, str, str]], dict[tuple[str, str, str], list[str]], dict]:
    """Every dependency pin declared by a manifest at ANY depth of repo_path.

    Returns (pins, manifests_by_pin, info). `pins` is de-duplicated (the same
    ecosystem/name/version declared by several manifests appears once, in
    first-seen order with the repository root first); `manifests_by_pin` maps
    each pin to the repo-relative directories ("." for the root) of every
    manifest that declares it; `info` carries the discovery totals plus the
    directories skipped because a manifest in them could not be read.

    A manifest that cannot be read skips only its own directory. If the
    repository ROOT cannot be read at all the OSError propagates, keeping the
    callers' existing "could not read a dependency manifest" behaviour.
    """
    from aletheore.manifests import manifest_dir_paths

    discovery = discover_manifests(repo_path)
    pins: list[tuple[str, str, str]] = []
    manifests_by_pin: dict[tuple[str, str, str], list[str]] = {}
    unreadable: list[str] = []
    for rel_dir, directory in manifest_dir_paths(repo_path):
        try:
            files = discovery["files"]
            parent = nuget_props_dir(rel_dir, files)
            dir_pins = directory_pins(
                directory, names=files.get(rel_dir, []), props_dir=repo_path / parent if parent else None
            )
        except OSError:
            if rel_dir == ".":
                raise
            unreadable.append(rel_dir)
            continue
        for pin in dir_pins:
            owners = manifests_by_pin.setdefault(pin, [])
            if not owners:
                pins.append(pin)
            if rel_dir not in owners:
                owners.append(rel_dir)
    info = {
        "manifest_dirs": list(discovery["dirs"]),
        "manifest_dirs_total": discovery["total"],
        "manifest_dirs_truncated": discovery["truncated"],
        "unreadable_manifest_dirs": unreadable,
    }
    return pins, manifests_by_pin, info


def _query_batch(pins: list[tuple[str, str, str]], timeout: int) -> list[dict]:
    """One result per pin, in order. Raises if any request fails, so a partial answer is never taken for a full one."""
    results: list[dict] = []
    for start in range(0, len(pins), OSV_MAX_QUERIES_PER_BATCH):
        results.extend(_query_one_batch(pins[start:start + OSV_MAX_QUERIES_PER_BATCH], timeout))
    return results


def _query_one_batch(pins: list[tuple[str, str, str]], timeout: int) -> list[dict]:
    queries = [
        {
            "package": {"name": name, "ecosystem": ecosystem},
            **({} if version == "*" else {"version": version}),
        }
        for name, version, ecosystem in pins
    ]
    body = json.dumps({"queries": queries}).encode("utf-8")
    request = urllib.request.Request(
        OSV_BATCH_URL, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    # B310: the URL is the fixed https OSV endpoint above, never a file: or custom scheme
    with urllib.request.urlopen(request, timeout=timeout, context=_tls_context()) as response:  # nosec B310
        payload = json.loads(response.read())
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise ValueError("response has no results list")
    return results


def _fetch_vuln_detail(vuln_id: str, timeout: int) -> dict:
    request = urllib.request.Request(OSV_VULN_URL_TEMPLATE.format(vuln_id=vuln_id))
    try:
        # B310: the URL is built from the fixed https OSV template, never a file: or custom scheme
        with urllib.request.urlopen(request, timeout=timeout, context=_tls_context()) as response:  # nosec B310
            return json.loads(response.read())
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        # One advisory's detail lookup failing isn't the same as the whole
        # check being unreachable - same reasoning as _fetch_one_license in
        # licenses.py. The caller still reports the finding, just without
        # a summary/severity.
        return {}


def _vulnerability_cache_key(ecosystem: str, name: str, version: str) -> str:
    return f"{ecosystem}|{name}|{version}"


def _load_vulnerability_cache(cache_path: Path) -> dict[str, dict]:
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _save_vulnerability_cache(cache_path: Path, cache: dict[str, dict]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache), encoding="utf-8")
    except (OSError, UnicodeEncodeError):
        # Best-effort: a failure to persist the cache must never fail the
        # vulnerability check itself. OSV advisory text (summaries,
        # descriptions) is arbitrary and not ASCII-only, so this needs the
        # same explicit-encoding pin as the AIR evidence pair - and, since
        # this cache's own comment already promises "must never fail",
        # UnicodeEncodeError/UnicodeDecodeError need to be caught
        # alongside OSError, not just implicitly avoided by pinning utf-8.
        pass


def check_vulnerabilities(
    repo_path: Path,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    cache_path: Path | None = None,
) -> dict:
    # Resolved inside the function body so a test monkeypatching
    # DEFAULT_VULNERABILITY_CACHE_PATH actually takes effect - see the
    # matching comment in licenses.py's check_dependency_licenses.
    if cache_path is None:
        cache_path = DEFAULT_VULNERABILITY_CACHE_PATH
    try:
        pins, manifests_by_pin, pin_info = collect_pins(repo_path)
    except OSError as exc:
        # Same "degrade this one section, not the whole scan" shape as the
        # OSV.dev-unreachable case below, extended to cover the manifest
        # reads above it: none of the _parse_*_pins() functions guard their
        # own read_text()/read_bytes() calls (a manifest's exists() check
        # followed by a separate read is a real TOCTOU race on any OS, and
        # on Windows a manifest path can also fail this way if it exceeds
        # the legacy MAX_PATH limit), so a failure here used to crash the
        # whole scan instead of just leaving vulnerability data unavailable.
        return {
            "checked": False,
            "reason": f"could not read a dependency manifest: {exc}",
            "findings": [],
        }
    if not pins:
        return {"checked": True, "reason": None, "findings": [], **_pin_info_fields(pin_info)}

    cache = _load_vulnerability_cache(cache_path)
    now = time.time()

    results: list[dict | None] = [None] * len(pins)
    uncached_indices: list[int] = []
    uncached_pins: list[tuple[str, str, str]] = []
    for index, (name, version, ecosystem) in enumerate(pins):
        key = _vulnerability_cache_key(ecosystem, name, version)
        cached = cache.get(key)
        if cached is not None and now - cached.get("cached_at", 0) < _VULNERABILITY_CACHE_TTL_SECONDS:
            results[index] = cached["result"]
        else:
            uncached_indices.append(index)
            uncached_pins.append((name, version, ecosystem))

    if uncached_pins:
        try:
            fresh_results = _query_batch(uncached_pins, timeout)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return {
                "checked": False,
                "reason": f"OSV.dev unreachable or timed out: {exc}",
                "findings": [],
            }
        except ValueError as exc:
            return {
                "checked": False,
                "reason": f"OSV.dev reply could not be read: {exc}",
                "findings": [],
            }
        for index, (name, version, ecosystem), result in zip(
            uncached_indices, uncached_pins, fresh_results
        ):
            results[index] = result
            cache[_vulnerability_cache_key(ecosystem, name, version)] = {
                "result": result,
                "cached_at": now,
            }
        _save_vulnerability_cache(cache_path, cache)

    vuln_entries: list[tuple[str, str, str, dict]] = [
        (name, version, ecosystem, vuln)
        for (name, version, ecosystem), result in zip(pins, results)
        for vuln in result.get("vulns", [])
    ]
    if not vuln_entries:
        return {"checked": True, "reason": None, "findings": [], **_pin_info_fields(pin_info)}

    # Each advisory detail is an independent blocking HTTP call - a thread
    # pool overlaps their network wait instead of paying it serially, same
    # fix as check_dependency_licenses' per-package lookups in licenses.py.
    # Submitted individually (not executor.map, which blocks later results
    # behind an earlier stuck one) with a per-future wall-clock timeout, for
    # the same reasons as LICENSE_FETCH_WALL_CLOCK_TIMEOUT_SECONDS.
    executor = ThreadPoolExecutor(max_workers=VULN_DETAIL_FETCH_CONCURRENCY)
    try:
        futures = [executor.submit(_fetch_vuln_detail, vuln["id"], timeout) for *_, vuln in vuln_entries]
        details = []
        for future in futures:
            try:
                details.append(future.result(timeout=VULN_DETAIL_FETCH_WALL_CLOCK_TIMEOUT_SECONDS))
            except FutureTimeoutError:
                details.append({})
    finally:
        executor.shutdown(wait=False)

    findings = []
    for (name, version, ecosystem, vuln), detail in zip(vuln_entries, details):
        summary = detail.get("summary") or (detail.get("details") or "")[:200]
        findings.append(
            {
                "ecosystem": ecosystem,
                "package": name,
                "installed_version": version,
                "advisory_id": vuln["id"],
                "summary": summary,
                "severity": detail.get("severity", []),
                "manifests": manifests_by_pin.get((name, version, ecosystem), ["."]),
            }
        )

    return {"checked": True, "reason": None, "findings": findings, **_pin_info_fields(pin_info)}


# CVSS v3.1 base-score metric weights (NVD/FIRST spec) - see
# https://www.first.org/cvss/v3-1/specification-document#7-1-Base-Metrics-Equations
_CVSS3_AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
_CVSS3_AC = {"L": 0.77, "H": 0.44}
_CVSS3_PR_UNCHANGED = {"N": 0.85, "L": 0.62, "H": 0.27}
_CVSS3_PR_CHANGED = {"N": 0.85, "L": 0.68, "H": 0.5}
_CVSS3_UI = {"N": 0.85, "R": 0.62}
_CVSS3_CIA = {"H": 0.56, "L": 0.22, "N": 0.0}

_SEVERITY_ORDER = ("critical", "high", "medium", "low")


def _cvss3_base_score(vector: str) -> float | None:
    """Parses a CVSS v3.x vector string (e.g. "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/
    S:U/C:N/I:N/A:H") and computes the base score per the official formula.
    Returns None if the vector is missing any required metric or uses a
    value this parser doesn't recognize - callers treat that the same as
    "no severity data," never as a guess."""
    metrics: dict[str, str] = {}
    for segment in vector.split("/"):
        if ":" in segment and not segment.startswith("CVSS"):
            key, _, value = segment.partition(":")
            metrics[key] = value

    try:
        av = _CVSS3_AV[metrics["AV"]]
        ac = _CVSS3_AC[metrics["AC"]]
        ui = _CVSS3_UI[metrics["UI"]]
        scope_changed = metrics["S"] == "C"
        pr = (_CVSS3_PR_CHANGED if scope_changed else _CVSS3_PR_UNCHANGED)[metrics["PR"]]
        c = _CVSS3_CIA[metrics["C"]]
        i = _CVSS3_CIA[metrics["I"]]
        a = _CVSS3_CIA[metrics["A"]]
    except KeyError:
        return None

    exploitability = 8.22 * av * ac * pr * ui
    iss = 1 - ((1 - c) * (1 - i) * (1 - a))
    if scope_changed:
        impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    else:
        impact = 6.42 * iss

    if impact <= 0:
        return 0.0

    raw = 1.08 * (impact + exploitability) if scope_changed else impact + exploitability
    # CVSS "roundup": round to one decimal, always rounding up (not
    # to-nearest) - e.g. 4.02 becomes 4.1, not 4.0.
    return min(math.ceil(min(raw, 10.0) * 10) / 10, 10.0)


def normalize_severity(osv_severity: list[dict]) -> str | None:
    """osv_severity is OSV's raw severity list: [{"type": "CVSS_V3", "score":
    "<vector string>"}, ...] (possibly also CVSS_V4 or other types this
    doesn't parse). Finds the first CVSS_V3 entry, computes its base score,
    and buckets it using the standard NVD qualitative rating scale. Returns
    None - not a guessed severity - when there's no parseable CVSS_V3 entry,
    so callers never treat "we don't know" as "this is low severity."""
    for entry in osv_severity or []:
        if entry.get("type") != "CVSS_V3":
            continue
        score = _cvss3_base_score(entry.get("score", ""))
        if score is None:
            continue
        if score >= 9.0:
            return "critical"
        if score >= 7.0:
            return "high"
        if score >= 4.0:
            return "medium"
        return "low"
    return None


def filter_by_severity(findings: list[dict], threshold: str | None) -> list[dict]:
    """threshold=None (no severity_threshold configured) returns findings
    unchanged. Otherwise keeps findings whose normalize_severity() is at or
    above threshold in the critical > high > medium > low ordering. A
    finding with no derivable severity is always kept - absence of CVSS
    data is not the same as low severity, and dropping it would silently
    hide a real finding rather than just declining to prioritize it."""
    if threshold is None:
        return findings
    threshold_index = _SEVERITY_ORDER.index(threshold)
    kept = []
    for finding in findings:
        severity = normalize_severity(finding.get("severity", []))
        if severity is None or _SEVERITY_ORDER.index(severity) <= threshold_index:
            kept.append(finding)
    return kept
