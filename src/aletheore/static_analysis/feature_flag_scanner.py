"""Find literal feature-flag reads and definitions that drift apart."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, SequenceNode

from aletheore.safe_io import read_text_or_none
from aletheore import safe_yaml
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, _rel
from aletheore.scope_filter import is_test_path
from aletheore.static_analysis._exclusions import excluded_dir_names

_MAX_FILES = 5_000
_MAX_DIRECTORIES = 20_000
_MAX_FILE_BYTES = 256_000
_MAX_TOTAL_BYTES = 32 * 1024 * 1024
_MAX_YAML_NODES = 20_000
_MAX_YAML_DEPTH = 80
_MAX_FINDINGS = 1_000
_FLAG_IDENTIFIER = re.compile(r"\b(?:FEATURE|FLAG)_[A-Z][A-Z0-9_]{1,100}\b")
_FLAG_ASSIGNMENT = re.compile(
    r"\b(?:const|let|var|final|val|static|readonly|export)?\s*"
    r"((?:FEATURE|FLAG)_[A-Z][A-Z0-9_]{1,100})\s*(?::[^=\n]+)?="
)
_FLAG_API = re.compile(
    r"\b(?:is_?feature_?enabled|feature_?enabled|is_?enabled|has_?feature|"
    r"feature_?flag|variation|is_?on|check_?feature)\s*\(\s*['\"]"
    r"([A-Za-z][A-Za-z0-9_.-]{0,127})['\"]",
    re.IGNORECASE,
)
_CONFIG_KEY = re.compile(r"['\"]?([A-Za-z][A-Za-z0-9_.-]{0,127})['\"]?\s*[:=]")


def _yaml_within_budget(text: str) -> bool:
    try:
        root = safe_yaml.safe_compose(text, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError):
        return False
    if root is None:
        return True
    stack = [(root, 0)]
    seen: set[int] = set()
    while stack:
        node, depth = stack.pop()
        identity = id(node)
        if identity in seen:
            continue
        seen.add(identity)
        if len(seen) > _MAX_YAML_NODES or depth > _MAX_YAML_DEPTH:
            return False
        if isinstance(node, MappingNode):
            stack.extend((child, depth + 1) for pair in node.value for child in pair)
        elif isinstance(node, SequenceNode):
            stack.extend((child, depth + 1) for child in node.value)
    return True


def _walk(root: Path) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    skipped: list[str] = []
    excluded = set(excluded_dir_names(root))
    directories = 0
    total_bytes = 0
    for current, dirs, names in os.walk(root, followlinks=False):
        directories += 1
        if directories > _MAX_DIRECTORIES:
            skipped.append(f"feature-flag scan reached its {_MAX_DIRECTORIES}-directory cap")
            break
        here = Path(current)
        dirs[:] = sorted(
            name for name in dirs
            if name not in excluded and not (here / name).is_symlink()
        )
        for name in sorted(names):
            path = here / name
            if path.is_symlink() or path.suffix.lower() not in LANGUAGE_BY_EXTENSION and "flag" not in name.lower() and "feature" not in name.lower():
                continue
            try:
                size = path.stat().st_size
            except OSError:
                skipped.append(f"{_rel(root, path) or path.name}: could not stat file")
                continue
            if size > _MAX_FILE_BYTES:
                skipped.append(f"{_rel(root, path) or path.name}: exceeds the feature-flag file-size limit")
                continue
            if len(files) >= _MAX_FILES or total_bytes + size > _MAX_TOTAL_BYTES:
                skipped.append("feature-flag scan reached its file or byte inventory cap")
                return files, skipped[:100]
            files.append(path)
            total_bytes += size
    return files, skipped[:100]


def _config_definitions(path: Path, text: str) -> set[str]:
    name = path.name.lower()
    if "flag" not in name and "feature" not in name:
        return set()
    if path.suffix.lower() in {".yaml", ".yml", ".json"}:
        if path.suffix.lower() in {".yaml", ".yml"} and not _yaml_within_budget(text):
            return set()
        try:
            data = json.loads(text) if path.suffix.lower() == ".json" else safe_yaml.safe_load(text)
        except (json.JSONDecodeError, yaml.YAMLError, RecursionError):
            return set()
        definitions: set[str] = set()
        stack = [data]
        wrappers = {"flags", "feature_flags", "featureflags", "features"}
        metadata = {"enabled", "value", "default", "description", "rollout", "percentage", "variants"}
        while stack:
            value = stack.pop()
            if isinstance(value, dict):
                for key, nested in value.items():
                    if not isinstance(key, str):
                        continue
                    if key.lower() in metadata:
                        continue
                    if key.lower() in wrappers or isinstance(nested, (dict, list)):
                        if key.lower() not in wrappers:
                            definitions.add(key)
                        stack.append(nested)
                    else:
                        definitions.add(key)
            elif isinstance(value, list):
                stack.extend(value)
        return definitions
    return set(_CONFIG_KEY.findall(text))


def check_feature_flag_drift(repo_path: Path) -> dict:
    """Report literal flag reads with no local definition and stale definitions.

    Findings are hints: remote flag registries and dynamic names cannot be
    resolved by a repository-local deterministic scan.
    """
    root = Path(repo_path).resolve()
    files, skipped = _walk(root)
    definition_locations: dict[str, tuple[str, int]] = {}
    uses: dict[str, list[tuple[str, int]]] = {}
    for path in files:
        relative = _rel(root, path)
        if relative is None or is_test_path(relative):
            continue
        text = read_text_or_none(path, encoding="utf-8", errors="strict", max_bytes=_MAX_FILE_BYTES)
        if text is None:
            skipped.append(f"{relative}: could not read UTF-8 source or config")
            continue
        for name in _config_definitions(path, text):
            match = re.search(rf"['\"]?{re.escape(name)}['\"]?\s*[:=]", text)
            definition_locations.setdefault(
                name,
                (relative, text.count("\n", 0, match.start()) + 1 if match else 1),
            )
        language_info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
        if language_info is None:
            continue
        identifier_definition_matches = list(_FLAG_ASSIGNMENT.finditer(text))
        identifier_definitions = {match.group(1) for match in identifier_definition_matches}
        for match in identifier_definition_matches:
            definition_locations.setdefault(
                match.group(1), (relative, text.count("\n", 0, match.start()) + 1)
            )
        for match in _FLAG_IDENTIFIER.finditer(text):
            name = match.group(0)
            if name not in identifier_definitions:
                uses.setdefault(name, []).append((relative, text.count("\n", 0, match.start()) + 1))
        for match in _FLAG_API.finditer(text):
            uses.setdefault(match.group(1), []).append((relative, text.count("\n", 0, match.start()) + 1))

    findings: list[dict] = []
    for name, occurrences in sorted(uses.items()):
        if name in definition_locations:
            continue
        for relative, line in occurrences[:5]:
            findings.append({
                "tool": "feature_flags",
                "rule_id": "feature-flag-used-but-not-defined",
                "severity": "minor",
                "type": "bug",
                "path": relative,
                "line": line,
                "message": f"Feature flag {name!r} is read here but no matching local definition was found.",
                "hint": True,
            })
            if len(findings) >= _MAX_FINDINGS:
                skipped.append(f"feature-flag findings reached their {_MAX_FINDINGS}-finding cap")
                return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}

    used_names = set(uses)
    for name in sorted(set(definition_locations) - used_names):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,127}|(?:FEATURE|FLAG)_[A-Z][A-Z0-9_]{1,100}", name):
            continue
        findings.append({
            "tool": "feature_flags",
            "rule_id": "feature-flag-defined-but-unused",
            "severity": "minor",
            "type": "bug",
            "path": definition_locations[name][0],
            "line": definition_locations[name][1],
            "message": f"Feature flag {name!r} is defined locally but no literal use was found.",
            "hint": True,
        })
        if len(findings) >= _MAX_FINDINGS:
            skipped.append(f"feature-flag findings reached their {_MAX_FINDINGS}-finding cap")
            break
    return {"checked": True, "findings": findings, "tools_skipped": skipped[:100]}
