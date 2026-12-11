"""Resolve runtime stack frames to symbols in the scanned repository."""

import re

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


_JVM_EXTENSIONS = (".java", ".kt", ".scala", ".groovy")


def _jvm_class_path(frame: dict) -> str | None:
    """`com.shipping.Util.label` in `Util.java` is the file `com/shipping/Util.java`."""
    file, function = frame.get("file") or "", (frame.get("function") or "").split("/")[-1]
    if not file.endswith(_JVM_EXTENSIONS) or "/" in file or "." not in function:
        return None
    klass = function.rsplit(".", 1)[0].split("$")[0]
    if not klass.endswith(file.rsplit(".", 1)[0]):
        return None
    return klass.replace(".", "/") + "." + file.rsplit(".", 1)[1]


def _method_name(function: str | None) -> str | None:
    """The bare method name from a runtime function label: `async Cart.sum [as total]` gives `sum`."""
    name = re.sub(r"\s*\[as [^\]]+\]", "", function or "").replace("async ", "").replace("new ", "").strip()
    name = re.split(r"[.#:]", name)[-1]
    return name if re.fullmatch(r"[A-Za-z_$][\w$]*", name) else None


def _resolve_frame(modules: list[dict], frame: dict) -> dict:
    if not frame.get("in_app", True):
        return _unavailable(frame)
    frame_path = (frame.get("file") or "").replace("\\", "/")
    jvm_path = _jvm_class_path(frame)
    if jvm_path:
        frame_path = jvm_path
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
    symbols = _symbols_of(module)
    symbol = _innermost(line, symbols, "function") if isinstance(line, int) else None
    if symbol is None:
        method = _method_name(frame.get("function"))
        in_class = _innermost(line, symbols, "class") if isinstance(line, int) else None
        if method and in_class:
            # The scanner records the class but not this language's methods: the name comes from the trace.
            return normalize_resolution(
                kind="symbol", file=module["path"], line=line, end_line=in_class.end, symbol=method, confidence="inferred"
            )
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


def resolve_runtime_error(evidence: dict, text: str) -> dict | None:
    """Parse a pasted stack trace and resolve each frame; None when it holds no frame."""
    from aletheore.runtime_trace import parse_stack_trace

    parsed = parse_stack_trace(text)
    if parsed is None:
        return None

    def with_resolutions(frames: list[dict]) -> list[dict]:
        return [{"frame": f, "resolution": r} for f, r in zip(frames, resolve_frames(evidence, frames))]

    result = {
        "exception_type": parsed["exception_type"],
        "exception_value": parsed["exception_value"],
        "frames": with_resolutions(parsed["frames"]),
    }
    if parsed.get("causes"):
        result["causes"] = [
            {"exception_type": c["exception_type"], "exception_value": c["exception_value"], "frames": with_resolutions(c["frames"])}
            for c in parsed["causes"]
        ]
    return result
