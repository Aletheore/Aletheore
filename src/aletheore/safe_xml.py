"""Bounded-policy XML parsing for repository and registry data.

XML manifests are input, not trusted configuration. The standard library
parser does not fetch external entities, but policy parsers should reject DTDs
and entities outright so entity expansion cannot consume unbounded resources
and behavior stays consistent across supported Python/Expat versions.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as _ElementTree
from defusedxml.common import DefusedXmlException

Element = Any
ElementTree = Any
ParseError = _ElementTree.ParseError
MAX_XML_BYTES = 8 * 1024 * 1024


def fromstring(source: str | bytes) -> Any:
    try:
        if isinstance(source, bytes):
            raw = source
        else:
            if len(source) > MAX_XML_BYTES:
                raise ParseError(f"XML document exceeds {MAX_XML_BYTES}-byte limit")
            raw = source.encode("utf-8")
        if len(raw) > MAX_XML_BYTES:
            raise ParseError(f"XML document exceeds {MAX_XML_BYTES}-byte limit")
        return _ElementTree.fromstring(
            raw,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except DefusedXmlException as exc:
        raise ParseError("DTD and entity declarations are not allowed") from exc


def parse(source: str | Path) -> Any:
    try:
        with Path(source).open("rb") as xml_file:
            raw = xml_file.read(MAX_XML_BYTES + 1)
        if len(raw) > MAX_XML_BYTES:
            raise ParseError(f"XML document exceeds {MAX_XML_BYTES}-byte limit")
        return _ElementTree.parse(
            io.BytesIO(raw),
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except DefusedXmlException as exc:
        raise ParseError("DTD and entity declarations are not allowed") from exc
