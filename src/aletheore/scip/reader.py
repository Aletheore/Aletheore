"""Read a SCIP index (scip.proto) from its protobuf wire format, with no protobuf dependency.

Only the fields Aletheore uses are decoded; unknown fields are skipped. Typed ranges (fields 8-11) take
precedence over the deprecated int-list ranges (fields 1 and 7). Columns are returned exactly as encoded:
the document's `position_encoding` says what unit they are in, and conversion needs the source text.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

ROLE_DEFINITION = 0x1
ROLE_IMPORT = 0x2


MAX_DOCUMENTS = 200_000
MAX_OCCURRENCES = 5_000_000   # an index is repository-controlled input; these bound what decoding it can allocate
MAX_SYMBOLS = 2_000_000


class ScipError(Exception):
    """The bytes are not a readable SCIP index."""


@dataclass(frozen=True)
class Occurrence:
    line: int
    col: int
    end_line: int
    end_col: int
    symbol: str
    roles: int
    enclosing: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class Relationship:
    symbol: str
    is_reference: bool = False
    is_implementation: bool = False
    is_type_definition: bool = False
    is_definition: bool = False


@dataclass(frozen=True)
class SymbolInfo:
    symbol: str
    kind: int = 0
    relationships: list[Relationship] = field(default_factory=list)
    display_name: str = ""


@dataclass
class Document:
    path: str
    language: str = ""
    position_encoding: int = 0
    occurrences: list[Occurrence] = field(default_factory=list)
    symbols: list[SymbolInfo] = field(default_factory=list)


@dataclass
class ScipIndex:
    tool_name: str = ""
    tool_version: str = ""
    project_root: str = ""
    documents: list[Document] = field(default_factory=list)
    external_symbols: list[SymbolInfo] = field(default_factory=list)


def _fields(data: bytes):
    """Yield (field_number, wire_type, value) for one message; value is int or bytes."""
    pos, n = 0, len(data)
    while pos < n:
        key, pos = _varint(data, pos)
        number, wire = key >> 3, key & 7
        if number == 0:
            raise ScipError("field number 0")
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 2:
            size, pos = _varint(data, pos)
            if pos + size > n:
                raise ScipError("length-delimited field runs past the end")
            value, pos = data[pos : pos + size], pos + size
        elif wire == 1:
            if pos + 8 > n:
                raise ScipError("truncated fixed64")
            value, pos = int.from_bytes(data[pos : pos + 8], "little"), pos + 8
        elif wire == 5:
            if pos + 4 > n:
                raise ScipError("truncated fixed32")
            value, pos = int.from_bytes(data[pos : pos + 4], "little"), pos + 4
        else:
            raise ScipError(f"unsupported wire type {wire}")
        yield number, wire, value


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(data) or shift > 63:
            raise ScipError("truncated or oversized varint")
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7


def _text(value) -> str:
    if not isinstance(value, bytes):
        raise ScipError("expected a string field")
    return value.decode("utf-8", "replace")


def _signed32(n: int) -> int:
    n &= 0xFFFFFFFF
    return n - (1 << 32) if n >= (1 << 31) else n


def _int_list(wire: int, value, into: list[int]) -> None:
    if wire == 2:
        pos = 0
        while pos < len(value):
            n, pos = _varint(value, pos)
            into.append(_signed32(n))
    else:
        into.append(_signed32(value))


def _typed_range(data: bytes, multi: bool) -> tuple[int, int, int, int]:
    got = {1: 0, 2: 0, 3: 0, 4: 0}
    for number, _w, value in _fields(data):
        if number in got and isinstance(value, int):
            got[number] = value
    if multi:
        return got[1], got[2], got[3], got[4]
    return got[1], got[2], got[1], got[3]


def _legacy_range(nums: list[int]) -> tuple[int, int, int, int] | None:
    if len(nums) == 3:
        return nums[0], nums[1], nums[0], nums[2]
    if len(nums) == 4:
        return nums[0], nums[1], nums[2], nums[3]
    return None


def _occurrence(data: bytes) -> Occurrence:
    legacy: list[int] = []
    legacy_enc: list[int] = []
    rng = enc = None
    symbol, roles = "", 0
    for number, wire, value in _fields(data):
        if number == 1:
            _int_list(wire, value, legacy)
        elif number == 2:
            symbol = _text(value)
        elif number == 3:
            roles = value if isinstance(value, int) else 0
        elif number == 7:
            _int_list(wire, value, legacy_enc)
        elif number in (8, 9):
            rng = _typed_range(value, multi=number == 9)
        elif number in (10, 11):
            enc = _typed_range(value, multi=number == 11)
    rng = rng or _legacy_range(legacy)
    if rng is None:
        raise ScipError("occurrence without a valid range")
    return Occurrence(rng[0], rng[1], rng[2], rng[3], symbol, roles, enc or _legacy_range(legacy_enc))


def _relationship(data: bytes) -> Relationship:
    symbol, flags = "", {2: False, 3: False, 4: False, 5: False}
    for number, _w, value in _fields(data):
        if number == 1:
            symbol = _text(value)
        elif number in flags and isinstance(value, int):
            flags[number] = bool(value)
    return Relationship(symbol, flags[2], flags[3], flags[4], flags[5])


def _symbol_info(data: bytes) -> SymbolInfo:
    symbol, kind, display, rels = "", 0, "", []
    for number, _w, value in _fields(data):
        if number == 1:
            symbol = _text(value)
        elif number == 4:
            rels.append(_relationship(value))
        elif number == 5:
            kind = value if isinstance(value, int) else 0
        elif number == 6:
            display = _text(value)
    return SymbolInfo(symbol, kind, rels, display)


def _document(data: bytes, budget: list[int]) -> Document:
    """`budget` is [occurrences left, symbols left] for the whole index."""
    d = Document("")
    for number, _w, value in _fields(data):
        if number == 1:
            d.path = _text(value)
        elif number == 2:
            budget[0] -= 1
            if budget[0] < 0:
                raise ScipError("index has too many occurrences")
            d.occurrences.append(_occurrence(value))
        elif number == 3:
            budget[1] -= 1
            if budget[1] < 0:
                raise ScipError("index has too many symbols")
            d.symbols.append(_symbol_info(value))
        elif number == 4:
            d.language = _text(value)
        elif number == 6:
            d.position_encoding = value if isinstance(value, int) else 0
    return d


def read_index_bytes(data: bytes) -> ScipIndex:
    index = ScipIndex()
    budget = [MAX_OCCURRENCES, MAX_SYMBOLS]
    try:
        for number, _w, value in _fields(data):
            if number == 1:
                for n2, _w2, v2 in _fields(value):
                    if n2 == 2:
                        for n3, _w3, v3 in _fields(v2):
                            if n3 == 1:
                                index.tool_name = _text(v3)
                            elif n3 == 2:
                                index.tool_version = _text(v3)
                    elif n2 == 3:
                        index.project_root = _text(v2)
            elif number == 2:
                if len(index.documents) >= MAX_DOCUMENTS:
                    raise ScipError("index has too many documents")
                index.documents.append(_document(value, budget))
            elif number == 3:
                budget[1] -= 1
                if budget[1] < 0:
                    raise ScipError("index has too many symbols")
                index.external_symbols.append(_symbol_info(value))
    except ScipError:
        raise
    except (ValueError, IndexError, TypeError) as exc:  # a malformed nested message
        raise ScipError(str(exc)) from exc
    if not index.documents and not index.tool_name and data:
        raise ScipError("no SCIP content found")
    return index


def read_index(path: Path) -> ScipIndex:
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise ScipError(f"cannot read {path}: {exc}") from exc
    return read_index_bytes(data)
