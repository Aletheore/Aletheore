"""Tiny protobuf encoder for building SCIP indexes in tests (mirrors scip.proto field numbers)."""
from __future__ import annotations


def _varint(n: int) -> bytes:
    if n < 0:
        n += 1 << 64
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _tag(field: int, wire: int) -> bytes:
    return _varint(field << 3 | wire)


def _vint(field: int, n: int) -> bytes:
    return _tag(field, 0) + _varint(n) if n else b""


def _bytes(field: int, data: bytes) -> bytes:
    return _tag(field, 2) + _varint(len(data)) + data


def _str(field: int, s: str) -> bytes:
    return _bytes(field, s.encode()) if s else b""


def _packed(field: int, nums) -> bytes:
    return _bytes(field, b"".join(_varint(n) for n in nums))


def _range_fields(rng, typed: bool, single: int, multi: int, legacy: int) -> bytes:
    if rng is None:
        return b""
    line, col, end_line, end_col = rng
    if typed:
        if line == end_line:
            return _bytes(single, _vint(1, line) + _vint(2, col) + _vint(3, end_col))
        return _bytes(multi, _vint(1, line) + _vint(2, col) + _vint(3, end_line) + _vint(4, end_col))
    return _packed(legacy, [line, col, end_col] if line == end_line else [line, col, end_line, end_col])


def occ(line, col, end_col, symbol, roles=0, enclosing=None, typed=True, end_line=None) -> bytes:
    """Occurrence. `enclosing` is (start_line, start_col, end_line, end_col)."""
    body = _range_fields((line, col, line if end_line is None else end_line, end_col), typed, 8, 9, 1)
    body += _str(2, symbol) + _vint(3, roles)
    body += _range_fields(enclosing, typed, 10, 11, 7)
    return body


def sym(symbol, kind=0, implements=(), display_name="") -> bytes:
    body = _str(1, symbol)
    for other in implements:
        body += _bytes(4, _str(1, other) + _vint(3, 1))
    return body + _vint(5, kind) + _str(6, display_name)


def doc(path, occurrences, symbols=(), encoding=1, language="") -> bytes:
    body = _str(1, path)
    for o in occurrences:
        body += _bytes(2, o)
    for s in symbols:
        body += _bytes(3, s)
    return body + _str(4, language) + _vint(6, encoding)


def encode_index(tool="test", version="1", documents=(), project_root="file:///repo", external=()) -> bytes:
    meta = _bytes(2, _str(1, tool) + _str(2, version)) + _str(3, project_root)
    out = _bytes(1, meta)
    for d in documents:
        out += _bytes(2, d)
    for s in external:
        out += _bytes(3, s)
    return out
