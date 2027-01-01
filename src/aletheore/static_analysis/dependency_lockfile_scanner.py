"""Repository-level checks for dependency lockfiles.

Unlike source rules, a missing-lockfile check must correlate sibling files, so
it runs over the manifest inventory instead of Semgrep's individual targets.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import tomllib
import time
import urllib.error
import urllib.parse
import urllib.request
import yaml
from concurrent.futures import TimeoutError as FutureTimeoutError
from functools import lru_cache
from pathlib import Path
from aletheore import safe_xml as ElementTree, safe_yaml

import certifi

from aletheore.manifests import discover_manifests
from aletheore.safe_io import read_text_or_none
from aletheore.network_audit import ContextPropagatingThreadPoolExecutor

_PUBLIC_REGISTRY_TIMEOUT_SECONDS = 2
_PUBLIC_REGISTRY_MAX_NAMES = 40
_PUBLIC_REGISTRY_MAX_WORKERS = 8
_PUBLIC_REGISTRY_WALL_TIMEOUT_SECONDS = 4
_PUBLIC_REGISTRY_CACHE_BUCKET_SECONDS = 600
_PUBLIC_REGISTRY_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
_COMMON_NPM_PACKAGES = frozenset({
    "axios", "chalk", "commander", "debug", "dotenv", "eslint", "express",
    "jest", "lodash", "moment", "next", "prettier", "react", "react-dom",
    "request", "typescript", "vue", "webpack", "yargs",
})
_COMMON_PYPI_PACKAGES = frozenset({
    "beautifulsoup4", "boto3", "cryptography", "django", "fastapi", "flask",
    "numpy", "pandas", "pillow", "psycopg2", "pytest", "pyyaml", "request",
    "requests", "sqlalchemy", "urllib3",
})


def _read(path: Path) -> str | None:
    return read_text_or_none(path)


def _lockfile_exists(repo: Path, directory: Path, names: tuple[str, ...]) -> bool:
    # Workspace lockfiles at an ancestor cover nested package manifests.
    current = directory
    while True:
        if any((current / name).is_file() and not (current / name).is_symlink() for name in names):
            return True
        if current == repo:
            return False
        try:
            current = current.parent
            current.relative_to(repo)
        except ValueError:
            return False


def _json_has_dependencies(path: Path, keys: tuple[str, ...]) -> bool:
    text = _read(path)
    if text is None:
        return False
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return False
    return isinstance(data, dict) and any(isinstance(data.get(key), dict) and data[key] for key in keys)


def _deno_config_data(path: Path) -> dict:
    """Read a Deno JSON/JSONC config without treating comments as dependencies."""
    text = _read(path)
    if text is None:
        return {}
    try:
        from aletheore.scanner.js_resolve import _strip_jsonc

        data = json.loads(_strip_jsonc(text))
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _deno_has_external_dependencies(data: dict) -> bool:
    """Check Deno import aliases for registry or remote dependencies."""
    def external(value: object) -> bool:
        return isinstance(value, str) and value.strip().casefold().startswith(("npm:", "jsr:", "http://", "https://"))

    imports = data.get("imports")
    if isinstance(imports, dict) and any(external(value) for value in imports.values()):
        return True
    scopes = data.get("scopes")
    if isinstance(scopes, dict):
        return any(
            isinstance(entries, dict) and any(external(value) for value in entries.values())
            for entries in scopes.values()
        )
    return False


def _toml_data(path: Path) -> dict:
    text = _read(path)
    if text is None:
        return {}
    try:
        value = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _has_dependency_table(data: dict, keys: tuple[str, ...]) -> bool:
    if any(isinstance(data.get(key), dict) and data[key] for key in keys):
        return True
    workspace = data.get("workspace", {})
    if isinstance(workspace, dict) and any(
        isinstance(workspace.get(key), dict) and workspace[key] for key in keys
    ):
        return True
    # Cargo supports target-specific dependency tables.
    targets = data.get("target", {})
    if isinstance(targets, dict):
        return any(
            isinstance(target, dict) and any(isinstance(target.get(key), dict) and target[key] for key in keys)
            for target in targets.values()
        )
    return False


def _has_nuget_dependencies(path: Path) -> bool:
    text = _read(path)
    if text is None:
        return False
    try:
        root = ElementTree.fromstring(text)
    except (ElementTree.ParseError, RecursionError):
        return False
    return any(element.tag.rsplit("}", 1)[-1] == "PackageReference" for element in root.iter())


def _maven_lockfile_name(path: Path) -> str | None:
    """Return the configured Maven-Lockfile output name, if the plugin is enabled.

    Maven has no built-in dependency lockfile. Only require/read the optional
    lock format when the project explicitly configures the Maven-Lockfile
    plugin; otherwise ordinary POMs would all be reported as missing a lock.
    """
    text = _read(path)
    if text is None:
        return None
    try:
        root = ElementTree.fromstring(text)
    except (ElementTree.ParseError, RecursionError):
        return None

    def child_text(node, name: str) -> str | None:
        for child in node:
            if child.tag.rsplit("}", 1)[-1] == name and child.text:
                return child.text.strip()
        return None

    for plugin in root.iter():
        if plugin.tag.rsplit("}", 1)[-1] != "plugin":
            continue
        if child_text(plugin, "artifactId") != "maven-lockfile":
            continue
        if child_text(plugin, "groupId") != "io.github.chains-project":
            continue
        configured_name = None
        for child in plugin:
            if child.tag.rsplit("}", 1)[-1] != "configuration":
                continue
            configured_name = child_text(child, "lockfileName")
            break
        if not configured_name:
            return "lockfile.json"
        # This scanner only accepts a JSON lockfile in the manifest directory.
        # Never resolve a repository-controlled lock name outside that scope
        # or let it alias the POM/frozen POM itself.
        if (
            Path(configured_name).name != configured_name
            or configured_name in {".", "..", "pom.xml", "pom.lockfile.xml"}
            or Path(configured_name).suffix.casefold() != ".json"
        ):
            return "lockfile.json"
        return configured_name
    return None


def _maven_locked_versions(path: Path) -> dict[str, set[str]]:
    """Extract Maven coordinates from Maven-Lockfile JSON v1/v2."""
    text = _read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return {}
    if not isinstance(data, dict) or data.get("lockFileVersion") not in {1, 2}:
        return {}

    versions: dict[str, set[str]] = {}
    artifacts = data.get("artifacts")
    artifact_table = artifacts if isinstance(artifacts, dict) else {}
    pending = []
    for key in ("dependencies", "mavenPlugins", "mavenExtensions", "boms"):
        value = data.get(key)
        if isinstance(value, list):
            pending.extend(value)
    visited: set[int] = set()
    while pending:
        item = pending.pop()
        if not isinstance(item, dict) or id(item) in visited:
            continue
        visited.add(id(item))
        if item.get("included") is False:
            continue
        artifact = artifact_table.get(item.get("artifact"), {})
        artifact = artifact if isinstance(artifact, dict) else {}
        package = item.get("artifact")
        package_name = None
        package_group = None
        package_version = None
        if isinstance(package, str) and package.startswith("pkg:maven/"):
            coordinate = package.removeprefix("pkg:maven/").split("?", 1)[0]
            coordinate, _, package_version = coordinate.partition("@")
            parts = coordinate.split("/")
            package_name = urllib.parse.unquote(parts[-1]) if parts else None
            package_group = urllib.parse.unquote("/".join(parts[:-1])) if len(parts) > 1 else None
        artifact_id = item.get("artifactId") or artifact.get("artifactId") or package_name
        group_id = item.get("groupId") or artifact.get("groupId") or package_group
        coordinate_name = f"{group_id}:{artifact_id}" if group_id and artifact_id else artifact_id
        selected_version = (
            item.get("selectedVersion") or item.get("version") or artifact.get("version") or package_version
        )
        # Maven group IDs are coordinates, not package-name aliases: preserve
        # their dots and case when constructing the groupId:artifactId key.
        if isinstance(coordinate_name, str) and isinstance(selected_version, str) and selected_version:
            versions.setdefault(coordinate_name, set()).add(selected_version.lstrip("v"))
        for key in ("children", "dependencies", "boms"):
            value = item.get(key)
            if isinstance(value, list):
                pending.extend(value)
    return versions


def _maven_frozen_pom_versions(path: Path) -> dict[str, set[str]]:
    """Extract explicit frozen dependency versions from Maven's generated POM."""
    text = _read(path)
    if text is None:
        return {}
    try:
        root = ElementTree.fromstring(text)
    except (ElementTree.ParseError, RecursionError):
        return {}
    versions: dict[str, set[str]] = {}
    for dependency in root.iter():
        if dependency.tag.rsplit("}", 1)[-1] != "dependency":
            continue
        group_id = artifact_id = version = None
        for child in dependency:
            name = child.tag.rsplit("}", 1)[-1]
            value = child.text.strip() if child.text else ""
            if name == "groupId":
                group_id = value
            elif name == "artifactId":
                artifact_id = value
            elif name == "version":
                version = value
        if group_id and artifact_id and version and "${" not in version:
            versions.setdefault(f"{group_id}:{artifact_id}", set()).add(version.lstrip("v"))
    return versions


def _dependency_lock_declarations(directory: Path, filenames: list[str]) -> list[tuple[str, tuple[str, ...]]]:
    declarations = []
    for deno_manifest in ("deno.json", "deno.jsonc"):
        if deno_manifest not in filenames:
            continue
        data = _deno_config_data(directory / deno_manifest)
        lock_config = data.get("lock", True)
        if lock_config is False or not _deno_has_external_dependencies(data):
            continue
        # Deno's default lockfile is deno.lock. Honour a configured simple
        # relative filename; unsafe paths are not followed outside the project.
        lock_name = "deno.lock"
        if isinstance(lock_config, dict) and isinstance(lock_config.get("path"), str):
            configured = Path(lock_config["path"])
            if not configured.is_absolute() and ".." not in configured.parts and configured.parts:
                lock_name = configured.as_posix().removeprefix("./")
        declarations.append((deno_manifest, (lock_name,)))
    if "pom.xml" in filenames:
        maven_lockfile = _maven_lockfile_name(directory / "pom.xml")
        if maven_lockfile is not None:
            declarations.append(("pom.xml", tuple(dict.fromkeys((maven_lockfile, "pom.lockfile.xml")))))

    if "package.json" in filenames:
        path = directory / "package.json"
        if _json_has_dependencies(path, ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")):
            declarations.append(("package.json", ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb")))

    if "pyproject.toml" in filenames:
        path = directory / "pyproject.toml"
        data = _toml_data(path)
        project = data.get("project", {})
        poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
        uses_poetry = isinstance(poetry, dict) and bool(poetry)
        declares = (
            isinstance(project, dict) and bool(project.get("dependencies") or project.get("optional-dependencies"))
        ) or (uses_poetry and _has_dependency_table(poetry, ("dependencies", "dev-dependencies")))
        if declares:
            locks = ("poetry.lock", "uv.lock", "pdm.lock") if uses_poetry else ("uv.lock", "pdm.lock", "poetry.lock")
            declarations.append(("pyproject.toml", locks))

    if "Pipfile" in filenames:
        data = _toml_data(directory / "Pipfile")
        if any(isinstance(data.get(group), dict) and data[group] for group in ("packages", "dev-packages")):
            declarations.append(("Pipfile", ("Pipfile.lock",)))

    if "pubspec.yaml" in filenames:
        try:
            data = safe_yaml.safe_load_file(directory / "pubspec.yaml")
        except (OSError, ValueError, yaml.YAMLError, RecursionError):
            data = None
        if isinstance(data, dict) and any(
            isinstance(data.get(group), dict) and data[group]
            for group in ("dependencies", "dev_dependencies")
        ):
            declarations.append(("pubspec.yaml", ("pubspec.lock",)))

    if "mix.exs" in filenames:
        text = _read(directory / "mix.exs") or ""
        if re.search(r"(?s)defp?\s+deps\s+do\b[\s\S]{0,100000}?\{\s*:[a-zA-Z0-9_]+\s*,", text):
            declarations.append(("mix.exs", ("mix.lock",)))

    if "Podfile" in filenames:
        text = _read(directory / "Podfile") or ""
        if re.search(r"(?m)^\s*pod\s+['\"]", text):
            declarations.append(("Podfile", ("Podfile.lock",)))

    if "vcpkg.json" in filenames:
        text = _read(directory / "vcpkg.json")
        try:
            data = json.loads(text) if text is not None else None
        except (json.JSONDecodeError, RecursionError):
            data = None
        dependencies = data.get("dependencies") if isinstance(data, dict) else None
        if isinstance(dependencies, list) and dependencies:
            declarations.append(("vcpkg.json", ("vcpkg-lock.json",)))

    for manifest in ("conanfile.txt", "conanfile.py"):
        if manifest not in filenames:
            continue
        text = _read(directory / manifest) or ""
        if manifest == "conanfile.txt":
            in_requires = False
            has_requires = False
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("[") and stripped.endswith("]"):
                    in_requires = stripped[1:-1].strip().lower() == "requires"
                elif in_requires and stripped and not stripped.startswith(("#", ";")):
                    has_requires = True
                    break
        else:
            has_requires = bool(re.search(
                r"(?m)^\s*requires\s*=\s*(?:\[\s*[^\]]+\]|\(\s*[^)]+\)|['\"][^'\"]+['\"])",
                text,
            )) or _conan_python_requirements_method_has_dependency(text)
        if has_requires:
            declarations.append((manifest, ("conan.lock",)))

    if "Cargo.toml" in filenames:
        data = _toml_data(directory / "Cargo.toml")
        if _has_dependency_table(data, ("dependencies", "dev-dependencies", "build-dependencies")):
            declarations.append(("Cargo.toml", ("Cargo.lock",)))

    if "go.mod" in filenames:
        text = _read(directory / "go.mod") or ""
        if re.search(r"(?m)^\s*require\s+(?:\([^)]*\)|\S+\s+v\S+)", text):
            declarations.append(("go.mod", ("go.sum",)))

    if "Gemfile" in filenames:
        text = _read(directory / "Gemfile") or ""
        if re.search(r"(?m)^\s*gem\s+[\"']", text):
            declarations.append(("Gemfile", ("Gemfile.lock",)))

    if "composer.json" in filenames:
        if _json_has_dependencies(directory / "composer.json", ("require", "require-dev")):
            declarations.append(("composer.json", ("composer.lock",)))

    if "Package.swift" in filenames:
        text = _read(directory / "Package.swift") or ""
        if re.search(r"\.package\s*\(", text):
            declarations.append(("Package.swift", ("Package.resolved",)))

    project_files = [name for name in filenames if name.endswith(".csproj")]
    for name in project_files:
        path = directory / name
        if _has_nuget_dependencies(path):
            declarations.append((name, ("packages.lock.json",)))

    if "build.gradle" in filenames or "build.gradle.kts" in filenames:
        name = "build.gradle" if "build.gradle" in filenames else "build.gradle.kts"
        text = _read(directory / name) or ""
        if re.search(r"(?i)lockAllConfigurations\s*\(\s*\)|lockAllConfigurations\s*=\s*true", text):
            declarations.append((name, ("gradle.lockfile",)))

    return declarations


def _conan_python_requirements_method_has_dependency(text: str) -> bool:
    """Recognize static self.requires calls inside Conan's requirements method."""
    method_indent: int | None = None
    for line in text.splitlines():
        if method_indent is None:
            match = re.match(r"^(?P<indent>[ \t]*)def\s+requirements\s*\(", line)
            if match:
                method_indent = len(match.group("indent").expandtabs(8))
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line[: len(line) - len(line.lstrip(" \t"))].expandtabs(8))
        if indent <= method_indent:
            method_indent = None
            continue
        if re.search(r"\bself\s*\.\s*requires\s*\(", line):
            return True
    return False


def _finding(path: str, rule_id: str, message: str) -> dict:
    return {
        "tool": "dependency_lockfiles",
        "rule_id": rule_id,
        "severity": "minor",
        "type": "code_smell",
        "path": path,
        "line": 1,
        "message": message,
    }


def _normalized_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _one_edit_apart(left: str, right: str) -> bool:
    """Return whether names differ by one insertion, deletion, replacement or transposition."""
    if left == right or min(len(left), len(right)) < 4 or abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        mismatches = [index for index, (a, b) in enumerate(zip(left, right)) if a != b]
        if len(mismatches) == 1:
            return True
        return (
            len(mismatches) == 2
            and mismatches[1] == mismatches[0] + 1
            and left[mismatches[0]] == right[mismatches[1]]
            and left[mismatches[1]] == right[mismatches[0]]
        )
    shorter, longer = (left, right) if len(left) < len(right) else (right, left)
    short_index = long_index = skipped = 0
    while short_index < len(shorter) and long_index < len(longer):
        if shorter[short_index] == longer[long_index]:
            short_index += 1
            long_index += 1
        else:
            if skipped:
                return False
            skipped = 1
            long_index += 1
    return True


def _typosquat_names(name: str, ecosystem: str) -> list[str]:
    normalized = _normalized_package_name(name)
    popular = _COMMON_NPM_PACKAGES if ecosystem == "npm" else _COMMON_PYPI_PACKAGES
    normalized_popular = {_normalized_package_name(candidate) for candidate in popular}
    if normalized in normalized_popular:
        return []
    return sorted(
        candidate for candidate in normalized_popular
        if _one_edit_apart(normalized, _normalized_package_name(candidate))
    )


def _typosquat_findings(directory: Path, rel_dir: str, filenames: list[str]) -> list[dict]:
    """Suggest near-matches to a small curated npm/PyPI name set as review hints."""
    findings = []

    def add(path_name: str, name: str, line: int, ecosystem: str) -> None:
        if not name or name.startswith("@") or name.startswith((".", "/")):
            return
        matches = _typosquat_names(name, ecosystem)
        if not matches:
            return
        relative = path_name if rel_dir == "." else f"{rel_dir}/{path_name}"
        findings.append({
            "tool": "dependency_lockfiles",
            "rule_id": "dependency-name-near-popular-package",
            "severity": "minor",
            "type": "code_smell",
            "path": relative,
            "line": line,
            "hint": True,
            "message": (
                f"Dependency {name!r} is one edit from common {ecosystem} package name(s) "
                f"{', '.join(matches)}. Confirm the intended package and publisher; name similarity alone does not establish typosquatting."
            ),
        })

    if "package.json" in filenames:
        path = directory / "package.json"
        text = _read(path)
        try:
            data = json.loads(text) if text is not None else None
        except (json.JSONDecodeError, RecursionError):
            data = None
        if isinstance(data, dict):
            for group in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
                entries = data.get(group)
                if isinstance(entries, dict):
                    for name in entries:
                        if isinstance(name, str):
                            line = next((index for index, content in enumerate(text.splitlines(), 1) if f'"{name}"' in content), 1)
                            add("package.json", name, line, "npm")

    requirements_path = directory / "requirements.txt"
    if "requirements.txt" in filenames:
        text = _read(requirements_path) or ""
        for line_number, raw in enumerate(text.splitlines(), 1):
            line = raw.split(";", 1)[0].split("#", 1)[0].strip()
            match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^]]+\])?(?:\s|[<>=!~@]|$)", line)
            if match and not line.startswith(("-", ".", "/")):
                add("requirements.txt", match.group(1), line_number, "PyPI")

    if "pyproject.toml" in filenames:
        path = directory / "pyproject.toml"
        text = _read(path)
        data = _toml_data(path)
        specs = []
        project = data.get("project", {})
        if isinstance(project, dict):
            specs.extend(spec for spec in project.get("dependencies", []) if isinstance(spec, str))
            optional = project.get("optional-dependencies", {})
            if isinstance(optional, dict):
                specs.extend(spec for group in optional.values() if isinstance(group, list) for spec in group if isinstance(spec, str))
        poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
        if isinstance(poetry, dict):
            for group in ("dependencies", "dev-dependencies"):
                values = poetry.get(group, {})
                if isinstance(values, dict):
                    specs.extend(name for name in values if name.lower() != "python")
        for spec in specs:
            match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^]]+\])?(?:\s|[<>=!~@]|$)", spec)
            if match:
                name = match.group(1)
                line = next((index for index, content in enumerate((text or "").splitlines(), 1) if name.lower() in content.lower()), 1)
                add("pyproject.toml", name, line, "PyPI")

    return findings


def _private_npm_scopes(directory: Path, repo_path: Path) -> set[str]:
    scopes: set[str] = set()
    current = directory
    while True:
        for filename in (".npmrc", ".yarnrc", ".yarnrc.yml"):
            text = _read(current / filename) or ""
            for match in re.finditer(
                r"(?im)^\s*@([a-z0-9._-]+):registry\s*=\s*[\"']?(https?://[^\s\"']+)", text
            ):
                if "registry.npmjs.org" not in (urllib.parse.urlsplit(match.group(2)).hostname or "").lower():
                    scopes.add(match.group(1).lower())
            # Yarn Berry maps a scope to npmRegistryServer in a nested block.
            for match in re.finditer(
                r"(?ims)^\s{2}([a-z0-9._-]+):\s*\n\s{4}npmRegistryServer:\s*[\"']?(https?://[^\s\"']+)",
                text,
            ):
                if "registry.npmjs.org" not in (urllib.parse.urlsplit(match.group(2)).hostname or "").lower():
                    scopes.add(match.group(1).lower())
        if current == repo_path:
            break
        try:
            current = current.parent
            current.relative_to(repo_path)
        except ValueError:
            break
    return scopes


def _private_pypi_index_configured(directory: Path, repo_path: Path, filenames: list[str]) -> bool:
    texts = []
    for filename in ("pip.conf", ".pip/pip.conf", "pip.ini"):
        current = directory
        while True:
            texts.append(_read(current / filename) or "")
            if current == repo_path:
                break
            try:
                current = current.parent
                current.relative_to(repo_path)
            except ValueError:
                break
    for filename in ("requirements.txt", "pyproject.toml"):
        if filename in filenames:
            texts.append(_read(directory / filename) or "")
    if "pyproject.toml" in filenames:
        data = _toml_data(directory / "pyproject.toml")
        tool = data.get("tool", {})
        uv_indexes = tool.get("uv", {}).get("index", []) if isinstance(tool, dict) else []
        poetry_sources = tool.get("poetry", {}).get("source", []) if isinstance(tool, dict) else []
        for index in [*(uv_indexes if isinstance(uv_indexes, list) else []), *(poetry_sources if isinstance(poetry_sources, list) else [])]:
            url = index.get("url") if isinstance(index, dict) else None
            if isinstance(url, str):
                hostname = urllib.parse.urlsplit(url).hostname or ""
                if hostname.lower() not in {"pypi.org", "www.pypi.org", "pypi.python.org"}:
                    return True
    for text in texts:
        for match in re.finditer(r"(?im)^\s*(?:--)?(?:index-url|extra-index-url)\s*(?:=|\s)\s*(https?://\S+)", text):
            hostname = urllib.parse.urlsplit(match.group(1)).hostname or ""
            if hostname.lower() not in {"pypi.org", "www.pypi.org", "pypi.python.org"}:
                return True
    return False


def _python_internal_prefixes(directory: Path, filenames: list[str]) -> set[str]:
    prefixes = {"internal", "private", "company", "corp"}
    if "pyproject.toml" in filenames:
        project = _toml_data(directory / "pyproject.toml").get("project", {})
        project_name = project.get("name") if isinstance(project, dict) else None
        if isinstance(project_name, str):
            token = re.split(r"[-_.]+", project_name.strip().lower(), maxsplit=1)[0]
            if len(token) >= 3:
                prefixes.add(token)
    return prefixes


def _pypi_names(directory: Path, filenames: list[str]) -> set[str]:
    names: set[str] = set()
    if "requirements.txt" in filenames:
        for line in (_read(directory / "requirements.txt") or "").splitlines():
            match = re.match(r"^\s*([A-Za-z0-9_.-]+)(?:\[[^]]+\])?(?:\s|[<>=!~@]|$)", line.split("#", 1)[0])
            if match and not match.group(1).startswith((".", "/")):
                names.add(_normalized_package_name(match.group(1)))
    if "pyproject.toml" in filenames:
        data = _toml_data(directory / "pyproject.toml")
        project = data.get("project", {})
        if isinstance(project, dict):
            for value in project.get("dependencies", []) if isinstance(project.get("dependencies"), list) else []:
                if isinstance(value, str) and (match := re.match(r"^([A-Za-z0-9_.-]+)", value)):
                    names.add(_normalized_package_name(match.group(1)))
            optional = project.get("optional-dependencies", {})
            if isinstance(optional, dict):
                for group in optional.values():
                    if isinstance(group, list):
                        for value in group:
                            if isinstance(value, str) and (match := re.match(r"^([A-Za-z0-9_.-]+)", value)):
                                names.add(_normalized_package_name(match.group(1)))
        poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
        if isinstance(poetry, dict):
            for group in ("dependencies", "dev-dependencies"):
                values = poetry.get(group, {})
                if isinstance(values, dict):
                    names.update(_normalized_package_name(name) for name in values if isinstance(name, str) and name.lower() != "python")
    prefixes = _python_internal_prefixes(directory, filenames)
    return {
        name for name in names
        if any(name == prefix or name.startswith(prefix + "-") for prefix in prefixes)
    }


@lru_cache(maxsize=512)
def _public_registry_exists(ecosystem: str, name: str, cache_bucket: int) -> bool | None:
    """True/False for public existence, None when the registry could not answer."""
    if ecosystem == "npm":
        encoded = urllib.parse.quote(name, safe="@")
        url = f"https://registry.npmjs.org/{encoded}"
    else:
        url = f"https://pypi.org/pypi/{urllib.parse.quote(name, safe='')}/json"
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"registry.npmjs.org", "pypi.org"}:
        return None
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Aletheore-SCA"})
    try:
        with urllib.request.urlopen(  # nosec B310 - generated URL is restricted to HTTPS npm/PyPI hosts
            request,
            timeout=_PUBLIC_REGISTRY_TIMEOUT_SECONDS,
            context=_PUBLIC_REGISTRY_SSL_CONTEXT,
        ) as response:
            response.read(32 * 1024)
        return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        return None
    except (OSError, ValueError, TimeoutError):
        return None


def _dependency_confusion_findings(
    repo_path: Path, directory: Path, rel_dir: str, filenames: list[str], max_names: int
) -> tuple[list[dict], int, int, bool]:
    candidates: set[tuple[str, str, str]] = set()
    scopes = _private_npm_scopes(directory, repo_path)
    if scopes and "package.json" in filenames:
        text = _read(directory / "package.json")
        try:
            package = json.loads(text) if text is not None else None
        except (json.JSONDecodeError, RecursionError):
            package = None
        if isinstance(package, dict):
            for group in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
                values = package.get(group)
                if isinstance(values, dict):
                    for name in values:
                        if isinstance(name, str) and name.startswith("@") and "/" in name:
                            scope = name[1:].split("/", 1)[0].lower()
                            if scope in scopes:
                                candidates.add(("npm", name, "package.json"))
    if _private_pypi_index_configured(directory, repo_path, filenames):
        candidates.update(("PyPI", name, "requirements.txt" if "requirements.txt" in filenames else "pyproject.toml")
                         for name in _pypi_names(directory, filenames))
    selected = sorted(candidates)[:max_names]
    if not selected:
        return [], 0, 0, bool(candidates)
    executor = ContextPropagatingThreadPoolExecutor(max_workers=_PUBLIC_REGISTRY_MAX_WORKERS)
    futures = {
        executor.submit(
            _public_registry_exists,
            ecosystem.lower() if ecosystem == "npm" else "pypi",
            name,
            int(time.time() // _PUBLIC_REGISTRY_CACHE_BUCKET_SECONDS),
        ): (ecosystem, name, manifest)
        for ecosystem, name, manifest in selected
    }
    findings = []
    unavailable = 0
    try:
        for future, (ecosystem, name, manifest) in futures.items():
            try:
                exists = future.result(timeout=_PUBLIC_REGISTRY_WALL_TIMEOUT_SECONDS)
            except FutureTimeoutError:
                exists = None
            if exists is None:
                unavailable += 1
                continue
            if not exists:
                continue
            path = manifest if rel_dir == "." else f"{rel_dir}/{manifest}"
            manifest_text = _read(directory / manifest) or ""
            line = next(
                (index for index, content in enumerate(manifest_text.splitlines(), 1)
                 if re.search(rf"(?i)(?<![A-Za-z0-9_.-]){re.escape(name)}(?![A-Za-z0-9_.-])", content)),
                1,
            )
            findings.append({
                "tool": "dependency_lockfiles",
                "rule_id": "dependency-confusion-public-name-collision",
                "severity": "minor",
                "type": "code_smell",
                "path": path,
                "line": line,
                "hint": True,
                "message": (
                    f"Internally scoped {ecosystem} dependency {name!r} also exists on the public registry. "
                    "Confirm private registry priority, package ownership, and namespace protections."
                ),
            })
    finally:
        executor.shutdown(wait=False)
    return findings, unavailable, len(selected), len(candidates) > len(selected)


def _npm_consistency_findings(directory: Path, rel_manifest: str) -> list[dict]:
    manifest_text = _read(directory / "package.json")
    lock_text = _read(directory / "package-lock.json")
    if manifest_text is None or lock_text is None:
        return []
    try:
        manifest = json.loads(manifest_text)
        lock = json.loads(lock_text)
    except (json.JSONDecodeError, RecursionError):
        return []
    if not isinstance(manifest, dict) or not isinstance(lock, dict):
        return []
    declared = {}
    for group in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        values = manifest.get(group)
        if isinstance(values, dict):
            declared.update({name: spec for name, spec in values.items() if isinstance(spec, str)})
    if not declared:
        return []

    root_package = (lock.get("packages") or {}).get("") if isinstance(lock.get("packages"), dict) else None
    locked_specs = {}
    resolved_versions = {}
    if isinstance(root_package, dict):
        for group in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            values = root_package.get(group)
            if isinstance(values, dict):
                locked_specs.update({name: spec for name, spec in values.items() if isinstance(spec, str)})
    lock_packages = lock.get("packages")
    if isinstance(lock_packages, dict):
        for name, spec in declared.items():
            entry = lock_packages.get(f"node_modules/{name}")
            if isinstance(entry, dict) and isinstance(entry.get("version"), str):
                resolved_versions[name] = entry["version"]
    lock_dependencies = lock.get("dependencies")
    if isinstance(lock_dependencies, dict):
        for name, item in lock_dependencies.items():
            if isinstance(item, dict) and isinstance(item.get("version"), str):
                locked_specs.setdefault(name, item["version"])
                resolved_versions.setdefault(name, item["version"])

    mismatches = [name for name, spec in declared.items() if name not in locked_specs]
    for name, spec in declared.items():
        if name not in locked_specs:
            continue
        # package-lock v2+ records the manifest spec at the root; v1 records
        # only resolved versions, so exact declarations can be compared there.
        if isinstance(root_package, dict) and name in locked_specs:
            if locked_specs[name] != spec:
                mismatches.append(name)
        if re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", spec) and resolved_versions.get(name) != spec:
            mismatches.append(name)
    if mismatches:
        names = ", ".join(sorted(set(mismatches))[:8])
        return [_finding(rel_manifest, "dependency-lockfile-out-of-sync", f"package.json and package-lock.json disagree about declared dependencies: {names}.")]
    return []


def _python_manifest_dependencies(directory: Path, filenames: list[str]) -> dict[str, str | None]:
    requirements = {}
    if "requirements.txt" in filenames:
        text = _read(directory / "requirements.txt") or ""
        for line in text.splitlines():
            line = line.split(";", 1)[0].split("#", 1)[0].strip()
            match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^]]+\])?\s*(.*)$", line)
            if match and not line.startswith(("-", ".", "/")):
                pin = re.search(r"(?:===|==)\s*([0-9][^,\s]*)", match.group(2))
                requirements[_normalized_package_name(match.group(1))] = pin.group(1) if pin else None
    if "pyproject.toml" in filenames:
        data = _toml_data(directory / "pyproject.toml")
        project = data.get("project", {})
        if isinstance(project, dict):
            for spec in project.get("dependencies", []) if isinstance(project.get("dependencies"), list) else []:
                if isinstance(spec, str):
                    match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^]]+\])?", spec)
                    if match:
                        pin = re.search(r"(?:===|==)\s*([0-9][^,\s]*)", spec)
                        requirements[_normalized_package_name(match.group(1))] = pin.group(1) if pin else None
            optional = project.get("optional-dependencies", {})
            if isinstance(optional, dict):
                for group in optional.values():
                    if not isinstance(group, list):
                        continue
                    for spec in group:
                        if isinstance(spec, str):
                            match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^]]+\])?", spec)
                            if match:
                                pin = re.search(r"(?:===|==)\s*([0-9][^,\s]*)", spec)
                                requirements[_normalized_package_name(match.group(1))] = pin.group(1) if pin else None
        tool = data.get("tool", {})
        poetry = tool.get("poetry", {}) if isinstance(tool, dict) else {}
        if isinstance(poetry, dict):
            for group in ("dependencies", "dev-dependencies"):
                values = poetry.get(group, {})
                if isinstance(values, dict):
                    for name, spec in values.items():
                        if name.lower() == "python":
                            continue
                        version = spec.get("version") if isinstance(spec, dict) else spec
                        if isinstance(version, str):
                            exact = re.fullmatch(r"\s*=?\s*(\d+(?:\.\d+)+(?:[-+][A-Za-z0-9.-]+)?)\s*", version)
                            requirements[_normalized_package_name(name)] = exact.group(1) if exact else None
    if "Pipfile" in filenames:
        data = _toml_data(directory / "Pipfile")
        for group in ("packages", "dev-packages"):
            values = data.get(group, {})
            if not isinstance(values, dict):
                continue
            for name, spec in values.items():
                version = spec.get("version") if isinstance(spec, dict) else spec
                exact = re.fullmatch(r"\s*==\s*(\d+(?:\.\d+)+(?:[-+][A-Za-z0-9.-]+)?)\s*", version) if isinstance(version, str) else None
                requirements[_normalized_package_name(name)] = exact.group(1) if exact else None
    return requirements


def _python_lock_dependencies(directory: Path, filenames: list[str]) -> dict[str, str]:
    lock_name = next((name for name in ("poetry.lock", "uv.lock", "pdm.lock") if (directory / name).is_file()), None)
    if lock_name:
        data = _toml_data(directory / lock_name)
        packages = data.get("package", [])
        if isinstance(packages, list):
            return {
                _normalized_package_name(pkg["name"]): str(pkg["version"])
                for pkg in packages
                if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) and isinstance(pkg.get("version"), str)
            }
    if (directory / "requirements.lock").is_file():
        text = _read(directory / "requirements.lock") or ""
        result = {}
        for line in text.splitlines():
            match = re.match(r"^\s*([A-Za-z0-9_.-]+)(?:\[[^]]+\])?\s*==\s*([0-9][^,\s#]*)", line)
            if match:
                result[_normalized_package_name(match.group(1))] = match.group(2)
        return result
    if (directory / "Pipfile.lock").is_file():
        versions: dict[str, str] = {}
        for name, resolved in _pipfile_locked_versions(directory / "Pipfile.lock").items():
            if len(resolved) == 1:
                versions[name] = next(iter(resolved))
        return versions
    return {}


def _simple_declared_version(spec: object) -> str | None:
    """Return a version only when a manifest asks for one exact release."""
    if not isinstance(spec, str):
        return None
    exact = re.fullmatch(r"\s*(?:==|=)?\s*(\d+\.\d+(?:\.\d+)+(?:[-+][A-Za-z0-9.-]+)?)\s*", spec)
    return exact.group(1) if exact else None


def _resolved_consistency_finding(
    manifest: str,
    lockfile: str,
    declarations: dict[str, str | None],
    locked: dict[str, set[str]],
) -> list[dict]:
    mismatches = [
        name for name, version in declarations.items()
        if name not in locked or (version is not None and version not in locked[name])
    ]
    if not mismatches:
        return []
    names = ", ".join(sorted(mismatches)[:8])
    return [_finding(
        manifest,
        "dependency-lockfile-out-of-sync",
        f"{manifest} and {lockfile} disagree about declared dependencies: {names}.",
    )]


def _pubspec_manifest_dependencies(directory: Path) -> dict[str, str | None]:
    try:
        data = safe_yaml.safe_load_file(directory / "pubspec.yaml")
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        return {}
    declarations: dict[str, str | None] = {}
    if not isinstance(data, dict):
        return declarations
    for group in ("dependencies", "dev_dependencies"):
        values = data.get(group, {})
        if not isinstance(values, dict):
            continue
        for name, spec in values.items():
            if isinstance(name, str):
                declarations[_normalized_package_name(name)] = _simple_declared_version(spec)
    return declarations


def _podfile_manifest_dependencies(directory: Path) -> dict[str, str | None]:
    declarations = {}
    text = _read(directory / "Podfile") or ""
    for match in re.finditer(r"(?m)^\s*pod\s+['\"]([^'\"]+)['\"](?:\s*,\s*['\"]([^'\"]+)['\"])?", text):
        declarations[_normalized_package_name(match.group(1))] = _simple_declared_version(match.group(2))
    return declarations


def _mix_manifest_dependencies(directory: Path) -> dict[str, str | None]:
    declarations = {}
    text = _read(directory / "mix.exs") or ""
    for match in re.finditer(r"\{\s*:([A-Za-z0-9_]+)\s*,\s*['\"]([^'\"]+)['\"]", text):
        declarations[_normalized_package_name(match.group(1))] = _simple_declared_version(match.group(2))
    return declarations


def _cargo_consistency_findings(directory: Path, rel_manifest: str) -> list[dict]:
    manifest = _toml_data(directory / "Cargo.toml")
    lock = _toml_data(directory / "Cargo.lock")
    packages = lock.get("package", [])
    if not isinstance(packages, list):
        return []
    locked: dict[str, set[str]] = {}
    for package in packages:
        if isinstance(package, dict) and isinstance(package.get("name"), str) and isinstance(package.get("version"), str):
            locked.setdefault(_normalized_package_name(package["name"]), set()).add(package["version"])
    declarations: dict[str, str | None] = {}
    sections = ("dependencies", "dev-dependencies", "build-dependencies")
    tables = [manifest]
    targets = manifest.get("target", {})
    if isinstance(targets, dict):
        tables.extend(target for target in targets.values() if isinstance(target, dict))
    workspace = manifest.get("workspace", {})
    if isinstance(workspace, dict) and isinstance(workspace.get("dependencies"), dict):
        tables.append(workspace)
    for table in tables:
        for section in sections:
            values = table.get(section, {})
            if isinstance(values, dict):
                for name, spec in values.items():
                    actual_name = spec.get("package", name) if isinstance(spec, dict) else name
                    version = spec.get("version") if isinstance(spec, dict) else spec
                    if isinstance(actual_name, str):
                        exact = re.fullmatch(r"\s*=\s*(\d+(?:\.\d+)+(?:[-+][A-Za-z0-9.-]+)?)\s*", version) if isinstance(version, str) else None
                        declarations[_normalized_package_name(actual_name)] = exact.group(1) if exact else None
    missing = [name for name, version in declarations.items() if name not in locked or (version and version not in locked[name])]
    if missing:
        names = ", ".join(sorted(missing)[:8])
        return [_finding(rel_manifest, "dependency-lockfile-out-of-sync", f"Cargo.toml dependencies are missing or use different exact versions in Cargo.lock: {names}.")]
    return []


def _go_consistency_findings(directory: Path, rel_manifest: str) -> list[dict]:
    mod_text = _read(directory / "go.mod") or ""
    sum_text = _read(directory / "go.sum")
    if sum_text is None:
        return []
    requirements = []
    in_block = False
    for raw in mod_text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if line.startswith("require ("):
            in_block = True
            continue
        if in_block and line == ")":
            in_block = False
            continue
        parts = line[8:].split() if line.startswith("require ") and not in_block else line.split() if in_block else []
        if len(parts) >= 2 and parts[1].startswith("v"):
            requirements.append((parts[0], parts[1]))
    def escaped_module_path(module: str) -> str:
        return re.sub(r"[A-Z]", lambda match: "!" + match.group(0).lower(), module)

    checksums = set()
    for line in sum_text.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            checksums.add((parts[0], parts[1].removesuffix("/go.mod")))
    missing = [
        f"{module}@{version}"
        for module, version in requirements
        if (escaped_module_path(module), version) not in checksums
    ]
    if missing:
        names = ", ".join(missing[:5])
        return [_finding(rel_manifest, "dependency-lockfile-out-of-sync", f"go.mod requirements are missing matching checksums in go.sum: {names}.")]
    return []


def _dependency_consistency_findings(repo_path: Path, rel_dir: str, directory: Path, filenames: list[str]) -> list[dict]:
    findings = []
    if "package.json" in filenames and (directory / "package-lock.json").is_file():
        rel = "package.json" if rel_dir == "." else f"{rel_dir}/package.json"
        findings.extend(_npm_consistency_findings(directory, rel))
    if ("requirements.txt" in filenames or "pyproject.toml" in filenames) and any(
        (directory / lock).is_file() for lock in ("requirements.lock", "poetry.lock", "uv.lock", "pdm.lock")
    ):
        declared = _python_manifest_dependencies(directory, filenames)
        locked = _python_lock_dependencies(directory, filenames)
        mismatches = [
            name for name, version in declared.items()
            if name not in locked or (version is not None and locked.get(name) != version)
        ]
        if mismatches:
            names = ", ".join(sorted(mismatches)[:8])
            rel = "pyproject.toml" if "pyproject.toml" in filenames else "requirements.txt"
            rel = rel if rel_dir == "." else f"{rel_dir}/{rel}"
            findings.append(_finding(rel, "dependency-lockfile-out-of-sync", f"Python manifests and lockfile disagree about dependencies: {names}."))
    if "Pipfile" in filenames and (directory / "Pipfile.lock").is_file():
        declared = _python_manifest_dependencies(directory, ["Pipfile"])
        locked = {
            name: next(iter(versions))
            for name, versions in _pipfile_locked_versions(directory / "Pipfile.lock").items()
            if len(versions) == 1
        }
        mismatches = [
            name for name, version in declared.items()
            if name not in locked or (version is not None and locked.get(name) != version)
        ]
        if mismatches:
            names = ", ".join(sorted(mismatches)[:8])
            rel = "Pipfile" if rel_dir == "." else f"{rel_dir}/Pipfile"
            findings.append(_finding(rel, "dependency-lockfile-out-of-sync", f"Pipfile and Pipfile.lock disagree about dependencies: {names}."))
    for manifest, lockfile, declaration_fn, lock_key in (
        ("pubspec.yaml", "pubspec.lock", _pubspec_manifest_dependencies, "packages"),
        ("Podfile", "Podfile.lock", _podfile_manifest_dependencies, "PODS"),
        ("mix.exs", "mix.lock", _mix_manifest_dependencies, None),
    ):
        if manifest not in filenames or not (directory / lockfile).is_file():
            continue
        declarations = declaration_fn(directory)
        if lock_key is None:
            locked = _mix_locked_versions(directory / lockfile)
        else:
            locked = _yaml_locked_versions(directory / lockfile, key=lock_key)
        rel = manifest if rel_dir == "." else f"{rel_dir}/{manifest}"
        findings.extend(_resolved_consistency_finding(rel, lockfile, declarations, locked))
    if "Cargo.toml" in filenames and (directory / "Cargo.lock").is_file():
        rel = "Cargo.toml" if rel_dir == "." else f"{rel_dir}/Cargo.toml"
        findings.extend(_cargo_consistency_findings(directory, rel))
    if "go.mod" in filenames and (directory / "go.sum").is_file():
        rel = "go.mod" if rel_dir == "." else f"{rel_dir}/go.mod"
        findings.extend(_go_consistency_findings(directory, rel))
    return findings


def _add_locked_version(versions: dict[str, set[str]], name: object, version: object) -> None:
    if not isinstance(name, str) or not isinstance(version, str):
        return
    name = _normalized_package_name(name)
    if name and version:
        versions.setdefault(name, set()).add(version.lstrip("v"))


def _npm_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return {}
    versions: dict[str, set[str]] = {}
    packages = data.get("packages") if isinstance(data, dict) else None
    if isinstance(packages, dict):
        for package_path, item in packages.items():
            if not isinstance(item, dict) or not item.get("version") or not package_path:
                continue
            package_name = package_path.rsplit("node_modules/", 1)[-1]
            if package_name:
                _add_locked_version(versions, item.get("name") or package_name, item.get("version"))
    else:
        def walk(dependencies: object) -> None:
            if not isinstance(dependencies, dict):
                return
            for name, item in dependencies.items():
                if not isinstance(item, dict):
                    continue
                _add_locked_version(versions, name, item.get("version"))
                walk(item.get("dependencies"))

        walk(data.get("dependencies") if isinstance(data, dict) else None)
    return versions


def _toml_locked_versions(path: Path) -> dict[str, set[str]]:
    data = _toml_data(path)
    packages = data.get("package", [])
    versions: dict[str, set[str]] = {}
    if isinstance(packages, list):
        for item in packages:
            if isinstance(item, dict):
                _add_locked_version(versions, item.get("name"), item.get("version"))
    return versions


def _composer_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return {}
    versions: dict[str, set[str]] = {}
    if isinstance(data, dict):
        for group in ("packages", "packages-dev"):
            for item in data.get(group, []) if isinstance(data.get(group), list) else []:
                if isinstance(item, dict):
                    _add_locked_version(versions, item.get("name"), item.get("version"))
    return versions


def _swift_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return {}
    versions: dict[str, set[str]] = {}
    pins = data.get("pins", []) if isinstance(data, dict) else []
    if isinstance(pins, list):
        for item in pins:
            if isinstance(item, dict):
                state = item.get("state", {})
                _add_locked_version(versions, item.get("identity") or item.get("package"), state.get("version") if isinstance(state, dict) else None)
    return versions


def _nuget_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return {}
    versions: dict[str, set[str]] = {}
    dependencies = data.get("dependencies", {}) if isinstance(data, dict) else {}
    if isinstance(dependencies, dict):
        for framework in dependencies.values():
            if not isinstance(framework, dict):
                continue
            for name, item in framework.items():
                if isinstance(item, dict):
                    _add_locked_version(versions, name, item.get("resolved"))
    return versions


def _gradle_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path)
    if text is None:
        return {}
    versions: dict[str, set[str]] = {}
    for line in text.splitlines():
        coordinate = line.split("=", 1)[0].strip().split(":")
        if len(coordinate) == 3:
            _add_locked_version(versions, coordinate[1], coordinate[2])
    return versions


def _ruby_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path)
    if text is None:
        return {}
    versions: dict[str, set[str]] = {}
    in_specs = False
    for line in text.splitlines():
        if line.strip() == "specs:":
            in_specs = True
            continue
        if in_specs and line and not line[0].isspace():
            in_specs = False
        if in_specs:
            match = re.match(r"^\s{4}([^\s(]+) \(([^)]+)\)", line)
            if match:
                _add_locked_version(versions, match.group(1), match.group(2))
    return versions


def _pipfile_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path)
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return {}
    versions: dict[str, set[str]] = {}
    if isinstance(data, dict):
        for group in ("default", "develop"):
            packages = data.get(group)
            if not isinstance(packages, dict):
                continue
            for name, item in packages.items():
                if isinstance(item, dict):
                    version = item.get("version")
                    if isinstance(version, str):
                        _add_locked_version(versions, name, version.lstrip("="))
    return versions


def _yaml_locked_versions(path: Path, *, key: str) -> dict[str, set[str]]:
    try:
        data = safe_yaml.safe_load_file(path)
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        return {}
    versions: dict[str, set[str]] = {}
    packages = data.get(key) if isinstance(data, dict) else None
    if isinstance(packages, dict):
        for name, item in packages.items():
            if isinstance(item, dict):
                _add_locked_version(versions, name, item.get("version"))
    elif key == "PODS" and isinstance(packages, list):
        for item in packages:
            if isinstance(item, str):
                candidate = item
            elif isinstance(item, dict):
                candidate = next(iter(item), "")
            else:
                continue
            match = re.match(r"([^ (]+) \(([^)]+)\)", candidate)
            if match:
                _add_locked_version(versions, match.group(1), match.group(2))
    return versions


def _mix_locked_versions(path: Path) -> dict[str, set[str]]:
    text = _read(path) or ""
    versions: dict[str, set[str]] = {}
    for match in re.finditer(r'(?m)^\s*"([^"]+)":\s*\{\s*:hex\s*,\s*:[^,]+,\s*"([^"]+)"', text):
        _add_locked_version(versions, match.group(1), match.group(2))
    return versions


def _lockfile_versions(directory: Path, filenames: list[str]) -> list[tuple[str, dict[str, set[str]]]]:
    lockfiles = []
    for name in filenames:
        path = directory / name
        if name == "package-lock.json" or name == "npm-shrinkwrap.json":
            lockfiles.append((name, _npm_locked_versions(path)))
        elif name in {"Cargo.lock", "poetry.lock", "uv.lock", "pdm.lock"}:
            lockfiles.append((name, _toml_locked_versions(path)))
        elif name == "composer.lock":
            lockfiles.append((name, _composer_locked_versions(path)))
        elif name == "Package.resolved":
            lockfiles.append((name, _swift_locked_versions(path)))
        elif name == "packages.lock.json":
            lockfiles.append((name, _nuget_locked_versions(path)))
        elif name == "gradle.lockfile":
            lockfiles.append((name, _gradle_locked_versions(path)))
        elif name == "Gemfile.lock":
            lockfiles.append((name, _ruby_locked_versions(path)))
        elif name == "Pipfile.lock":
            lockfiles.append((name, _pipfile_locked_versions(path)))
        elif name == "pubspec.lock":
            lockfiles.append((name, _yaml_locked_versions(path, key="packages")))
        elif name == "Podfile.lock":
            lockfiles.append((name, _yaml_locked_versions(path, key="PODS")))
        elif name == "mix.lock":
            lockfiles.append((name, _mix_locked_versions(path)))
        elif "pom.xml" in filenames and _maven_lockfile_name(directory / "pom.xml") == name:
            lockfiles.append((name, _maven_locked_versions(path)))
        elif name == "pom.lockfile.xml" and "pom.xml" in filenames and _maven_lockfile_name(directory / "pom.xml") is not None:
            lockfiles.append((name, _maven_frozen_pom_versions(path)))
    return lockfiles


def _duplicate_major_findings(rel_dir: str, directory: Path, filenames: list[str]) -> list[dict]:
    findings = []
    for lockfile, versions in _lockfile_versions(directory, filenames):
        for name, resolved in sorted(versions.items()):
            majors = {match.group(1) for version in resolved if (match := re.match(r"^\s*(\d+)(?:\.|$)", version))}
            if len(majors) > 1:
                path = lockfile if rel_dir == "." else f"{rel_dir}/{lockfile}"
                visible_versions = ", ".join(sorted(resolved))
                findings.append(
                    _finding(
                        path,
                        "duplicate-dependency-major-versions",
                        f"The lockfile resolves {name} across multiple major versions: {visible_versions}.",
                    )
                )
    return findings


DEPENDENCY_CONFUSION_ENV = "ALETHEORE_CHECK_DEPENDENCY_CONFUSION"


def _dependency_confusion_enabled() -> bool:
    """The public-registry lookup is opt-in: it sends the names this scan judges private (a scoped npm
    package served from a private registry, a project-prefixed Python package) to registry.npmjs.org and pypi.org,
    which tells those registries, and anyone who can read their logs, the internal package names worth squatting."""
    return os.environ.get(DEPENDENCY_CONFUSION_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def check_dependency_lockfiles(repo_path: Path) -> dict:
    """Report known dependency manifests with declared dependencies but no lockfile."""
    repo_path = Path(repo_path).resolve()
    confusion_enabled = _dependency_confusion_enabled()
    discovery = discover_manifests(repo_path)
    findings = []
    registry_unavailable = 0
    registry_names_checked = 0
    registry_candidates_truncated = False
    for rel_dir, filenames in discovery["files"].items():
        directory = repo_path if rel_dir == "." else repo_path / rel_dir
        findings.extend(_typosquat_findings(directory, rel_dir, filenames))
        if confusion_enabled:
            confusion_findings, unavailable, checked, truncated = _dependency_confusion_findings(
                repo_path, directory, rel_dir, filenames,
                max(0, _PUBLIC_REGISTRY_MAX_NAMES - registry_names_checked),
            )
        else:
            confusion_findings, unavailable, checked, truncated = [], 0, 0, False
        findings.extend(confusion_findings)
        registry_unavailable += unavailable
        registry_names_checked += checked
        registry_candidates_truncated |= truncated
        findings.extend(_dependency_consistency_findings(repo_path, rel_dir, directory, filenames))
        findings.extend(_duplicate_major_findings(rel_dir, directory, filenames))
        for deno_manifest in ("deno.json", "deno.jsonc"):
            if deno_manifest not in filenames:
                continue
            deno_config = _deno_config_data(directory / deno_manifest)
            if deno_config.get("lock") is False and _deno_has_external_dependencies(deno_config):
                rel_path = deno_manifest if rel_dir == "." else f"{rel_dir}/{deno_manifest}"
                findings.append(_finding(
                    rel_path,
                    "dependency-lockfile-disabled",
                    "Deno external dependencies are declared while lockfile integrity is explicitly disabled.",
                ))
        for manifest, lockfiles in _dependency_lock_declarations(directory, filenames):
            if manifest == "pom.xml":
                # Maven-Lockfile generates one lockfile per module; a root
                # module's file does not cover a nested module's dependency tree.
                lock_exists = any(
                    (directory / name).is_file() and not (directory / name).is_symlink()
                    for name in lockfiles
                )
            else:
                lock_exists = _lockfile_exists(repo_path, directory, lockfiles)
            if lock_exists:
                continue
            rel_path = manifest if rel_dir == "." else f"{rel_dir}/{manifest}"
            expected = ", ".join(lockfiles)
            findings.append(
                {
                    "tool": "dependency_lockfiles",
                    "rule_id": "missing-dependency-lockfile",
                    "severity": "minor",
                    "type": "code_smell",
                    "path": rel_path,
                    "line": 1,
                    "message": f"Dependencies are declared in {manifest}, but no recognized lockfile ({expected}) was found in this directory or its workspace parents.",
                }
            )
    result = {"checked": True, "reason": None, "findings": findings}
    if not confusion_enabled:
        result["tools_skipped"] = [
            f"dependency-confusion public-registry lookups (opt-in - set {DEPENDENCY_CONFUSION_ENV}=1; "
            "it sends names that look private to npm and PyPI)"
        ]
    notes = []
    if registry_unavailable:
        notes.append(
            f"Public-registry dependency-confusion checks could not verify {registry_unavailable} candidate(s); "
            "no-clear result is not evidence that a name is private."
        )
    if registry_candidates_truncated:
        notes.append(f"Public-registry candidate checks capped at {_PUBLIC_REGISTRY_MAX_NAMES} names for this repository.")
    if notes:
        result["note"] = " ".join(notes)
    return result
