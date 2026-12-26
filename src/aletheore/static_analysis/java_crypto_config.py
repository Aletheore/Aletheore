"""Prove Java ECB fallback literals are overridden by local properties."""

from __future__ import annotations

import re
from pathlib import Path

from aletheore.safe_io import read_text_or_none


_ECB = re.compile(r"(?i)(?:AES\s*/\s*ECB|AES[-_](?:128|192|256)[-_]ECB)")
_SAFE_EXPLICIT_MODE = re.compile(r"(?i)(?:/|-)(?:CBC|GCM|CCM|CFB|OFB|CTR|XTS|KW)(?:/|-|$)")
_MAX_PROPERTIES_BYTES = 1_000_000


def _java_string(value: str) -> str:
    """Decode the small Java escape subset used in string literals."""
    return re.sub(r"\\([\\\"'])", r"\1", value)


def _resource_override_is_safe(root: Path, name: str, key: str) -> bool:
    # A duplicate classpath resource has order-dependent behavior. Keep the
    # finding unless the repository contains exactly one possible resource.
    matches: list[Path] = []
    for path in root.rglob(name):
        try:
            if path.is_file() and not any(part in {".git", "node_modules", "vendor", "build", "target"} for part in path.relative_to(root).parts):
                matches.append(path)
        except OSError:
            continue
    if len(matches) != 1:
        return False

    properties = read_text_or_none(matches[0], encoding="ISO-8859-1", max_bytes=_MAX_PROPERTIES_BYTES)
    if properties is None:
        return False
    lines = properties.splitlines()
    values: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("#", "!")):
            continue
        match = re.match(r"^\s*([^:=\s]+)\s*[:=\s]\s*(.*?)\s*$", line)
        if match and match.group(1) == key:
            values.append(match.group(2))
    if len(values) != 1:
        return False
    value = values[0]
    return bool(_SAFE_EXPLICIT_MODE.search(value)) and not bool(_ECB.search(value))


def finding_uses_proven_safe_java_crypto_override(path: Path, line: int, root: Path) -> bool:
    """Return true only for an ECB fallback literal with one safe local override."""
    if path.suffix.lower() != ".java" or line < 1:
        return False
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    lines = source.splitlines()
    if line > len(lines):
        return False
    # Match the finding's own line, then require the same variable to reach
    # Cipher.getInstance. This excludes examples, comments, and unused defaults.
    declaration = re.search(
        r"\b(?:String|var)\s+(\w+)\s*=\s*\w+\s*\.\s*getProperty\s*\(\s*\"([^\"]+)\"\s*,\s*\"([^\"]+)\"\s*\)",
        lines[line - 1],
    )
    if not declaration:
        return False
    variable, key, fallback = declaration.groups()
    if not _ECB.search(fallback):
        return False
    if not re.search(rf"\bCipher\s*\.\s*getInstance\s*\(\s*{re.escape(variable)}\s*\)", source):
        return False
    resource = re.search(r"getResourceAsStream\s*\(\s*\"([^\"]+\.properties)\"\s*\)", source)
    if not resource or Path(resource.group(1)).name != resource.group(1):
        return False
    return _resource_override_is_safe(root.resolve(), resource.group(1), key)
