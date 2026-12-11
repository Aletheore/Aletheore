"""Resolve runtime stack frames to symbols in the scanned repository."""

from aletheore.code_locator import _innermost, _symbols_of
from aletheore.evidence_resolution import normalize_resolution
from aletheore.trace_evidence.mapper import _same_file


def _parts(path: str) -> list[str]:
    return [p for p in path.replace("\\", "/").split("/") if p and not p.endswith(":")]


def _shared_suffix(a: str, b: str) -> int:
    count = 0
    for x, y in zip(reversed(_parts(a)), reversed(_parts(b))):
        if x != y:
            break
        count += 1
    return count


def _unavailable(frame: dict) -> dict:
    return normalize_resolution(kind="symbol", line=frame.get("line"), confidence="unavailable")


def _resolve_frame(modules: list[dict], frame: dict) -> dict:
    if not frame.get("in_app", True):
        return _unavailable(frame)
    frame_path = (frame.get("file") or "").replace("\\", "/")
    matches = [m for m in modules if _same_file(frame_path, m.get("path") or "")]
    if not matches:
        return _unavailable(frame)

    best = max(_shared_suffix(frame_path, m["path"]) for m in matches)
    top = [m for m in matches if _shared_suffix(frame_path, m["path"]) == best]
    line = frame.get("line")
    if len(top) > 1:
        return normalize_resolution(
            kind="symbol",
            line=line,
            confidence="weak",
            suggestion="ambiguous: " + ", ".join(sorted(m["path"] for m in top)),
        )

    module = top[0]
    symbol = _innermost(line, _symbols_of(module), "function") if isinstance(line, int) else None
    if symbol is None:
        return normalize_resolution(kind="symbol", file=module["path"], line=line, confidence="inferred")
    return normalize_resolution(
        kind="symbol",
        file=module["path"],
        line=line,
        end_line=symbol.end,
        symbol=symbol.name,
        confidence="exact",
    )


def resolve_frames(evidence: dict, frames: list[dict]) -> list[dict]:
    """One resolution per frame, in order. Never raises on missing evidence."""
    modules = ((evidence or {}).get("repository") or {}).get("modules") or []
    return [_resolve_frame(modules, frame) for frame in frames]
