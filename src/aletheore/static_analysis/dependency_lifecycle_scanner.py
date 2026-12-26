"""Registry-backed review hints for abandoned, deprecated, or yanked dependencies."""

from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import wait
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import certifi

from aletheore.vulnerabilities import collect_pins
from aletheore.network_audit import ContextPropagatingThreadPoolExecutor

_MAX_PACKAGES = 80
_MAX_RESPONSE_BYTES = 1024 * 1024
_REQUEST_TIMEOUT_SECONDS = 3
_TOTAL_LOOKUP_SECONDS = 12
_MAX_WORKERS = 8
_ALLOWED_REGISTRY_HOSTS = {
    "registry.npmjs.org", "pypi.org", "proxy.golang.org", "crates.io",
    "rubygems.org", "packagist.org", "api.nuget.org", "search.maven.org",
    "api.github.com",
}
_STALE_AFTER = timedelta(days=3 * 365)
_CACHE_BUCKET_SECONDS = 900
_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
_GITHUB_PACKAGE_RE = re.compile(r"^github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)/([A-Za-z0-9._-]+)$")
_MANIFESTS_BY_ECOSYSTEM = {
    "npm": ("package.json",),
    "PyPI": ("requirements.txt", "pyproject.toml"),
    "Go": ("go.mod",),
    "crates.io": ("Cargo.toml",),
    "Maven": ("pom.xml", "build.gradle", "build.gradle.kts"),
    "RubyGems": ("Gemfile", "Gemfile.lock", "*.gemspec"),
    "Packagist": ("composer.json",),
    "NuGet": ("packages.lock.json", "*.csproj"),
    "SwiftURL": ("Package.resolved",),
}


def _date(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _json(url: str, *, accept: str = "application/json") -> dict | list | None:
    try:
        parsed = urllib.parse.urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in _ALLOWED_REGISTRY_HOSTS
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
        ):
            return None
    except ValueError:
        return None
    request = urllib.request.Request(
        url,
        headers={"Accept": accept, "User-Agent": "Aletheore-dependency-lifecycle"},
    )
    with urllib.request.urlopen(  # nosec B310 - URL is restricted to an allowlisted HTTPS registry host
        request, timeout=_REQUEST_TIMEOUT_SECONDS, context=_SSL_CONTEXT
    ) as response:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_RESPONSE_BYTES:
        return None
    data = json.loads(raw)
    return data if isinstance(data, (dict, list)) else None


def _max_date(values) -> datetime | None:
    dates = [value for item in values if (value := _date(item)) is not None]
    return max(dates) if dates else None


def _npm_status(name: str) -> dict | None:
    url = f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}"
    data = _json(url, accept="application/vnd.npm.install-v1+json, application/json")
    if not isinstance(data, dict):
        return None
    times = data.get("time", {})
    releases = [value for key, value in times.items() if key not in {"created", "modified"}] if isinstance(times, dict) else []
    versions = data.get("versions", {})
    deprecated = {
        version for version, metadata in versions.items()
        if isinstance(metadata, dict) and isinstance(metadata.get("deprecated"), str) and metadata["deprecated"].strip()
    } if isinstance(versions, dict) else set()
    return {"latest_release": _max_date(releases), "deprecated_versions": deprecated, "yanked_versions": set()}


def _pypi_status(name: str) -> dict | None:
    url = f"https://pypi.org/pypi/{urllib.parse.quote(name, safe='')}/json"
    data = _json(url)
    if not isinstance(data, dict):
        return None
    info = data.get("info", {})
    releases = data.get("releases", {})
    release_dates = [
        file.get("upload_time_iso_8601") or file.get("upload_time")
        for files in releases.values() if isinstance(files, list)
        for file in files if isinstance(file, dict)
    ] if isinstance(releases, dict) else []
    yanked = {
        version for version, files in releases.items()
        if isinstance(files, list) and files and all(isinstance(file, dict) and file.get("yanked") is True for file in files)
    } if isinstance(releases, dict) else set()
    classifiers = info.get("classifiers", []) if isinstance(info, dict) else []
    inactive = any(isinstance(item, str) and item.lower().endswith(":: 7 - inactive") for item in classifiers)
    return {"latest_release": _max_date(release_dates), "deprecated": inactive, "yanked_versions": yanked}


def _go_proxy_path(name: str) -> str:
    return re.sub(r"[A-Z]", lambda match: "!" + match.group(0).lower(), name)


def _go_status(name: str) -> dict | None:
    path = urllib.parse.quote(_go_proxy_path(name), safe="/!@")
    data = _json(f"https://proxy.golang.org/{path}/@latest")
    if not isinstance(data, dict):
        return None
    return {"latest_release": _date(data.get("Time")), "deprecated_versions": set(), "yanked_versions": set()}


def _crates_status(name: str) -> dict | None:
    encoded = urllib.parse.quote(name, safe="")
    data = _json(f"https://crates.io/api/v1/crates/{encoded}/versions?per_page=100")
    if not isinstance(data, dict):
        return None
    versions = data.get("versions", [])
    release_date = _max_date(item.get("created_at") for item in versions if isinstance(item, dict))
    yanked = {item.get("num") for item in versions if isinstance(item, dict) and item.get("yanked") is True}
    return {"latest_release": release_date, "deprecated_versions": set(), "yanked_versions": yanked}


def _rubygems_status(name: str) -> dict | None:
    encoded = urllib.parse.quote(name, safe="")
    data = _json(f"https://rubygems.org/api/v1/versions/{encoded}.json")
    if not isinstance(data, list):
        return None
    release_date = _max_date(item.get("created_at") or item.get("built_at") for item in data if isinstance(item, dict))
    yanked = {str(item.get("number")) for item in data if isinstance(item, dict) and item.get("yanked") is True}
    return {"latest_release": release_date, "deprecated_versions": set(), "yanked_versions": yanked}


def _packagist_status(name: str) -> dict | None:
    encoded = urllib.parse.quote(name, safe="/")
    data = _json(f"https://packagist.org/packages/{encoded}.json")
    if not isinstance(data, dict):
        return None
    package = data.get("package", {})
    versions = package.get("versions", {}) if isinstance(package, dict) else {}
    release_dates = [item.get("time") for item in versions.values() if isinstance(item, dict)] if isinstance(versions, dict) else []
    return {
        "latest_release": _max_date(release_dates),
        "deprecated": bool(package.get("abandoned")) if isinstance(package, dict) else False,
        "deprecated_versions": set(),
        "yanked_versions": set(),
    }


def _nuget_status(name: str) -> dict | None:
    encoded = urllib.parse.quote(name.lower(), safe="")
    data = _json(f"https://api.nuget.org/v3/registration5-semver1/{encoded}/index.json")
    if not isinstance(data, dict):
        return None
    leaves = []
    for page in data.get("items", []):
        if not isinstance(page, dict):
            continue
        items = page.get("items")
        if isinstance(items, list):
            leaves.extend(items)
    published = []
    deprecated = set()
    unlisted = set()
    for leaf in leaves:
        entry = leaf.get("catalogEntry", {}) if isinstance(leaf, dict) else {}
        if not isinstance(entry, dict):
            continue
        version = entry.get("version")
        if entry.get("listed", True) and isinstance(entry.get("published"), str):
            published.append(entry["published"])
        if isinstance(version, str) and entry.get("deprecation"):
            deprecated.add(version)
        if isinstance(version, str) and entry.get("listed") is False:
            unlisted.add(version)
    return {"latest_release": _max_date(published), "deprecated_versions": deprecated,
            "yanked_versions": set(), "unlisted_versions": unlisted}


def _maven_status(name: str) -> dict | None:
    group, separator, artifact = name.partition(":")
    if not separator or not group or not artifact:
        return None
    query = f'g:"{group}" AND a:"{artifact}"'
    url = "https://search.maven.org/solrsearch/select?" + urllib.parse.urlencode(
        {"q": query, "rows": 1, "wt": "json", "core": "gav", "sort": "timestamp desc"}
    )
    data = _json(url)
    docs = data.get("response", {}).get("docs", []) if isinstance(data, dict) else []
    if not docs:
        return None
    timestamp = docs[0].get("timestamp") if isinstance(docs[0], dict) else None
    latest = (
        datetime.fromtimestamp(timestamp / 1000, timezone.utc)
        if isinstance(timestamp, (int, float))
        else _date(timestamp)
    )
    return {"latest_release": latest,
            "deprecated_versions": set(), "yanked_versions": set()}


def _swift_status(name: str) -> dict | None:
    match = _GITHUB_PACKAGE_RE.fullmatch(name)
    if not match:
        return None
    owner, repo = match.groups()
    repo = repo.removesuffix(".git")
    data = _json(f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=1")
    latest = _date(data[0].get("published_at")) if isinstance(data, list) and data and isinstance(data[0], dict) else None
    # Repositories often publish no GitHub Releases. Their last push is a
    # weaker but useful age signal; it does not imply a semantic release.
    repo_data = _json(f"https://api.github.com/repos/{owner}/{repo}")
    pushed_at = _date(repo_data.get("pushed_at")) if isinstance(repo_data, dict) else None
    return {
        "latest_release": latest or pushed_at,
        "latest_label": "GitHub release or repository push",
        "deprecated_versions": set(),
        "yanked_versions": set(),
    }


_PROVIDERS = {
    "npm": _npm_status,
    "PyPI": _pypi_status,
    "Go": _go_status,
    "crates.io": _crates_status,
    "Maven": _maven_status,
    "RubyGems": _rubygems_status,
    "Packagist": _packagist_status,
    "NuGet": _nuget_status,
    "SwiftURL": _swift_status,
}


@lru_cache(maxsize=1024)
def _package_status(ecosystem: str, name: str, cache_bucket: int) -> dict | None:
    provider = _PROVIDERS.get(ecosystem)
    if provider is None:
        return None
    try:
        return provider(name)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def check_dependency_lifecycle(repo_path: Path) -> dict:
    """Check lifecycle metadata for resolved packages across supported registries.

    Registry status is advisory and time-sensitive. Candidate count, response
    size, socket timeout, and overall wait are bounded. Missing registry data is
    reported as incomplete coverage, never as evidence that a dependency is
    current or non-deprecated.
    """
    root = Path(repo_path).resolve()
    try:
        pins, manifests_by_pin, pin_info = collect_pins(root)
    except OSError as exc:
        return {"checked": False, "reason": f"could not read dependency manifests: {exc}", "findings": []}
    unique_pins = list(dict.fromkeys(pins))
    names = list(dict.fromkeys((ecosystem, name) for name, _version, ecosystem in unique_pins))
    supported = [key for key in names if key[0] in _PROVIDERS]
    unsupported = [key for key in names if key[0] not in _PROVIDERS]
    selected = supported[:_MAX_PACKAGES]
    cache_bucket = int(time.time() // _CACHE_BUCKET_SECONDS)
    executor = ContextPropagatingThreadPoolExecutor(max_workers=_MAX_WORKERS)
    futures = {
        executor.submit(_package_status, ecosystem, name, cache_bucket): (ecosystem, name)
        for ecosystem, name in selected
    }
    done, pending = wait(futures, timeout=_TOTAL_LOOKUP_SECONDS)
    statuses = {futures[future]: future.result() for future in done if not future.cancelled()}
    for future in pending:
        future.cancel()
    executor.shutdown(wait=False)
    findings = []
    unavailable = 0
    threshold = _now() - _STALE_AFTER
    for name, version, ecosystem in unique_pins:
        status = statuses.get((ecosystem, name))
        if status is None:
            if ecosystem in _PROVIDERS:
                unavailable += 1
            continue
        original_version = version
        version = version.removeprefix("v")
        version_deprecated = version in status.get("deprecated_versions", set())
        package_deprecated = status.get("deprecated") is True
        yanked = version in status.get("yanked_versions", set())
        unlisted = version in status.get("unlisted_versions", set())
        latest = status.get("latest_release")
        if latest is None:
            unavailable += 1
        old = isinstance(latest, datetime) and latest < threshold
        if not (package_deprecated or version_deprecated or yanked or unlisted or old):
            continue
        if package_deprecated:
            rule_id = "dependency-deprecated-or-yanked"
            reason = "registry marks this package as abandoned or deprecated"
        elif version_deprecated or yanked:
            rule_id = "dependency-deprecated-or-yanked"
            reason = "registry marks this dependency version deprecated or yanked"
        elif unlisted:
            rule_id = "dependency-unlisted"
            reason = "registry no longer lists this dependency version"
        else:
            rule_id = "dependency-no-release-for-years"
            label = status.get("latest_label", "registry release")
            reason = f"latest {label} was {latest.date().isoformat()}"
        owners = manifests_by_pin.get((name, original_version, ecosystem), ["."])
        path = "."
        for owner in owners:
            package_dir = root if owner == "." else root / owner
            for filename in _MANIFESTS_BY_ECOSYSTEM.get(ecosystem, ()):
                matches = package_dir.glob(filename) if "*" in filename else [package_dir / filename]
                candidate = next((item for item in matches if item.is_file() and not item.is_symlink()), None)
                if candidate is not None:
                    path = candidate.relative_to(root).as_posix()
                    break
            if path != ".":
                break
        findings.append({
            "tool": "dependency_lifecycle",
            "rule_id": rule_id,
            "severity": "minor",
            "type": "code_smell",
            "path": path,
            "line": 1,
            "hint": True,
            "message": (
                f"{ecosystem} dependency {name!r} at {version!r}: {reason}. "
                "Review maintenance, security support, and migration options before upgrading or replacing it."
            ),
        })
    result = {"checked": True, "reason": None, "findings": findings}
    notes = []
    if unavailable:
        notes.append(f"Lifecycle metadata unavailable for {unavailable} package pin(s).")
    if unsupported:
        ecosystems = ", ".join(sorted({ecosystem for ecosystem, _name in unsupported}))
        notes.append(f"Lifecycle providers do not yet cover these package ecosystems: {ecosystems}.")
    if len(supported) > _MAX_PACKAGES:
        notes.append(f"Lifecycle checks capped at {_MAX_PACKAGES} package names for this repository.")
    if pin_info.get("dependency_tree_truncation_reasons"):
        notes.extend(pin_info["dependency_tree_truncation_reasons"])
    if notes:
        result["note"] = " ".join(notes)
    return result
