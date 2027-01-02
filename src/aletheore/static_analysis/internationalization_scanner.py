"""Find literal translation lookups missing from local locale catalogs.

This is a conservative review hint: computed keys, fallback catalogs outside the
repository, generated bundles, and runtime locale selection cannot be inferred.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore import safe_yaml
from aletheore.static_analysis._exclusions import excluded_dir_names

_MAX_FILES = 2_000
_MAX_DIRECTORIES = 20_000
_MAX_TREE_NODES = 50_000
_MAX_TREE_DEPTH = 64
_SOURCE_CHUNK_CHARS = 64 * 1024
_SOURCE_OVERLAP_CHARS = 2 * 1024
_LOCALE_PART = re.compile(r"^[a-z]{2,3}(?:[-_][a-z]{2})?$", re.I)
_LOCALE_FILE = re.compile(r"^[a-z]{2,3}(?:[-_][A-Z]{2})?\.(?:json|ya?ml|properties|arb)$", re.I)
_LOCALE_SUFFIX_FILE = re.compile(
    r"^(?P<catalog>.+?)[._-](?P<locale>[a-z]{2,3}(?:[-_][a-z]{2})?)\.(?:json|ya?ml|properties|arb)$",
    re.I,
)
_KNOWN_CATALOG_PREFIXES = {
    "common", "errors", "labels", "locale", "messages", "strings", "translation", "translations", "validation",
}


def _patterns(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern) for pattern in patterns)


_LOOKUP_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "python": _patterns(r"\b(?:gettext|ngettext|_|translate)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "javascript": _patterns(r"\b(?:i18n\.)?(?:t|translate)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "typescript": _patterns(r"\b(?:i18n\.)?(?:t|translate)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "go": _patterns(r"\b(?:i18n\.T|T|Gettext|gettext)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "rust": _patterns(r"\b(?:tr|gettext)!\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "java": _patterns(r"\b(?:getMessage|getString|getText)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "kotlin": _patterns(r"\b(?:getString|getText|stringResource)\s*\(\s*R\.string\.([A-Za-z0-9_.-]{1,256})"),
    "ruby": _patterns(r"\b(?:I18n\.)?(?:t|translate)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "php": _patterns(r"\b(?:__|_e|trans|trans_choice)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "c": _patterns(r"\b(?:gettext|dgettext|N_)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "cpp": _patterns(r"\b(?:gettext|dgettext|N_)\s*\(\s*['\"]([^'\"]{1,256})['\"]"),
    "csharp": _patterns(r"\b(?:GetString|GetLocalizedString)\s*\(\s*['\"]([^'\"]{1,256})['\"]", r"\bLocalizer\s*\[\s*['\"]([^'\"]{1,256})['\"]\s*\]"),
    "swift": _patterns(r"\bNSLocalizedString\s*\(\s*['\"]([^'\"]{1,256})['\"]", r"\bString\s*\(\s*localized\s*:\s*['\"]([^'\"]{1,256})['\"]"),
}


def _is_catalog(path: Path, repo: Path) -> bool:
    parts = path.relative_to(repo).parts
    lowered = {part.lower() for part in parts[:-1]}
    has_locale_dir = bool(lowered & {"locale", "locales", "i18n", "l10n", "translations", "lang", "langs"})
    locale_filename = bool(_LOCALE_FILE.fullmatch(path.name))
    locale_directory = any(_LOCALE_PART.fullmatch(part) for part in parts[:-1])
    named_catalog = path.name.lower() in {"translation.json", "translations.json", "messages.json", "messages.yaml", "messages.yml", "messages.properties"}
    suffix_match = _LOCALE_SUFFIX_FILE.fullmatch(path.name)
    locale_suffix_file = bool(
        suffix_match
        and (
            has_locale_dir
            or suffix_match.group("catalog").lower() in _KNOWN_CATALOG_PREFIXES
        )
    )
    return (
        has_locale_dir and (
            locale_filename or named_catalog or path.suffix.lower() == ".xml"
            or locale_suffix_file
        )
    ) or (locale_filename and locale_directory) or locale_suffix_file


def _walk_files(repo: Path) -> tuple[list[Path], list[str]]:
    excluded = excluded_dir_names(repo)
    paths: list[Path] = []
    skipped: list[str] = []
    directories_seen = 0
    for current, dirs, names in os.walk(repo, followlinks=False):
        directories_seen += 1
        if directories_seen > _MAX_DIRECTORIES:
            skipped.append(f"internationalization inventory reached its {_MAX_DIRECTORIES}-directory cap")
            break
        dirs[:] = [name for name in dirs if name not in excluded and not (Path(current) / name).is_symlink()]
        for name in sorted(names):
            path = Path(current) / name
            if path.is_symlink():
                continue
            if path.suffix.lower() not in LANGUAGE_BY_EXTENSION and not _is_catalog(path, repo):
                continue
            if len(paths) >= _MAX_FILES:
                skipped.append(f"{path.relative_to(repo).as_posix()}: internationalization inventory limit reached")
                return paths, skipped[:100]
            paths.append(path)
    return paths, skipped[:100]


def _flatten_keys(
    value: object,
    depth: int = 0,
    budget: list[int] | None = None,
    memo: dict[int, frozenset[str]] | None = None,
    active: set[int] | None = None,
) -> set[str]:
    if budget is None:
        budget = [_MAX_TREE_NODES]
    if memo is None:
        memo = {}
    if active is None:
        active = set()
    if not isinstance(value, (dict, list)):
        return set()
    identity = id(value)
    if identity in memo:
        return set(memo[identity])
    if identity in active:
        raise ValueError("catalog contains a recursive alias")
    budget[0] -= 1
    if budget[0] < 0 or depth > _MAX_TREE_DEPTH:
        raise ValueError("catalog exceeds structural limit")
    active.add(identity)
    keys: set[str] = set()
    try:
        if isinstance(value, dict):
            for key, child in value.items():
                if not isinstance(key, str):
                    continue
                if isinstance(child, (dict, list)):
                    keys.update(
                        f"{key}.{nested_key}" for nested_key in
                        _flatten_keys(child, depth + 1, budget, memo, active)
                    )
                else:
                    keys.add(key)
        else:
            for child in value:
                keys.update(_flatten_keys(child, depth + 1, budget, memo, active))
    finally:
        active.remove(identity)
    memo[identity] = frozenset(keys)
    return keys


def _parse_catalog(path: Path) -> set[str]:
    suffix = path.suffix.lower()
    if suffix in {".json", ".arb"}:
        with path.open("r", encoding="utf-8", errors="strict") as source:
            value = json.load(source)
        return _flatten_keys(value)
    if suffix in {".yaml", ".yml"}:
        from yaml.nodes import MappingNode, SequenceNode
        try:
            node = safe_yaml.safe_compose_file(path)
        except safe_yaml.YamlBudgetError as exc:
            raise ValueError(str(exc)) from exc
        if node is None:
            return set()
        stack = [(node, 1)]
        seen: set[int] = set()
        while stack:
            current, depth = stack.pop()
            if depth > _MAX_TREE_DEPTH:
                raise ValueError("catalog exceeds structural depth limit")
            if id(current) in seen:
                continue
            seen.add(id(current))
            if len(seen) > _MAX_TREE_NODES:
                raise ValueError("catalog exceeds structural node limit")
            if isinstance(current, MappingNode):
                stack.extend((child, depth + 1) for pair in current.value for child in pair)
            elif isinstance(current, SequenceNode):
                stack.extend((child, depth + 1) for child in current.value)
        try:
            return _flatten_keys(safe_yaml.safe_load_file(path))
        except safe_yaml.YamlBudgetError as exc:
            raise ValueError(str(exc)) from exc
    if suffix == ".properties":
        keys = set()
        with path.open("r", encoding="utf-8", errors="strict") as source:
            for line in source:
                if match := re.match(r"^\s*([^#!\s][^=:]*?)\s*[=:]", line):
                    keys.add(match.group(1).strip())
        return keys
    if suffix == ".xml":
        keys = set()
        pattern = re.compile(r"<string\s+name=['\"]([^'\"]+)['\"]")
        with path.open("r", encoding="utf-8", errors="strict") as source:
            for line in source:
                keys.update(match.group(1) for match in pattern.finditer(line))
        return keys
    return set()


def _source_lookups(path: Path, patterns: tuple[re.Pattern[str], ...]):
    """Extract literal lookups from bounded text windows, including minified source."""
    line_base = 1
    tail = ""
    with path.open("r", encoding="utf-8", errors="strict", newline=None) as source:
        while True:
            chunk = source.read(_SOURCE_CHUNK_CHARS)
            window = tail + chunk
            end_of_input = not chunk
            safe_end = len(window) if end_of_input else max(0, len(window) - _SOURCE_OVERLAP_CHARS)
            for pattern in patterns:
                for match in pattern.finditer(window):
                    if match.start() >= safe_end:
                        break
                    if "\n" in match.group(0):
                        continue
                    key = match.group(1).strip()
                    if key and not key.startswith(("http:", "https:")):
                        yield key, line_base + window.count("\n", 0, match.start())
            if end_of_input:
                break
            line_base += window.count("\n", 0, safe_end)
            tail = window[safe_end:]


def _catalog_group(path: Path, repo: Path) -> tuple[str, str]:
    relative = path.relative_to(repo)
    parts = list(relative.parts)
    locale_index = next((index for index, part in enumerate(parts[:-1]) if _LOCALE_PART.fullmatch(part)), None)
    if locale_index is not None:
        locale = parts[locale_index]
        parts[locale_index] = "{locale}"
    else:
        locale_match = _LOCALE_SUFFIX_FILE.fullmatch(path.name)
        if locale_match:
            locale = locale_match.group("locale")
            parts[-1] = f"{locale_match.group('catalog')}{{locale}}{path.suffix}"
            return Path(*parts).as_posix(), locale
        stem = path.stem
        if stem.lower() in {"translation", "translations", "messages"}:
            locale = "default"
        else:
            locale = stem
            parts[-1] = "{locale}" + path.suffix
    return Path(*parts).as_posix(), locale


def check_internationalization(repo_path: Path) -> dict:
    repo = Path(repo_path).resolve()
    files, tools_skipped = _walk_files(repo)
    usages: dict[str, list[tuple[str, int]]] = {}
    catalogs: dict[str, dict[str, set[str]]] = {}

    for path in files:
        relative = path.relative_to(repo).as_posix()
        if _is_catalog(path, repo):
            try:
                group, locale = _catalog_group(path, repo)
                catalogs.setdefault(group, {})[locale] = _parse_catalog(path)
            except json.JSONDecodeError:
                tools_skipped.append(f"{relative}: locale catalog contains invalid JSON")
            except RecursionError:
                tools_skipped.append(f"{relative}: locale catalog exceeds parser recursion limits")
            except UnicodeDecodeError:
                tools_skipped.append(f"{relative}: locale catalog is not valid UTF-8")
            except ValueError as exc:
                reason = "locale catalog contains a recursive alias" if "recursive alias" in str(exc) else "locale catalog exceeds structural limits"
                tools_skipped.append(f"{relative}: {reason}")
            except Exception as exc:  # noqa: BLE001 - malformed optional catalog is a skip
                tools_skipped.append(f"{relative}: could not parse locale catalog ({type(exc).__name__})")
            continue
        language = LANGUAGE_BY_EXTENSION.get(path.suffix.lower(), (None, None))[0]
        if language is None:
            continue
        patterns = _LOOKUP_PATTERNS.get(language, ())
        file_usages: dict[str, list[tuple[str, int]]] = {}
        try:
            for key, line_number in _source_lookups(path, patterns):
                file_usages.setdefault(key, []).append((relative, line_number))
        except (OSError, UnicodeDecodeError):
            tools_skipped.append(f"{relative}: could not read UTF-8 text")
        else:
            for key, locations in file_usages.items():
                usages.setdefault(key, []).extend(locations)

    findings = []
    if catalogs:
        for key, locations in sorted(usages.items()):
            missing_locales = sorted({
                locale
                for translations in catalogs.values()
                if any(key in keys for keys in translations.values())
                for locale, keys in translations.items()
                if key not in keys
            })
            if not missing_locales:
                continue
            for relative, line in locations:
                findings.append({
                    "tool": "internationalization",
                    "rule_id": "translation-key-missing-locale",
                    "severity": "minor",
                    "type": "bug",
                    "path": relative,
                    "line": line,
                    "message": f"Translation key {key!r} is missing from locale catalog(s): {', '.join(missing_locales)}.",
                    "hint": True,
                })

    unique = {(item["rule_id"], item["path"], item["line"], item["message"]): item for item in findings}
    return {"checked": True, "findings": list(unique.values()), "tools_skipped": tools_skipped}
