"""Parse a pasted stack trace (Python, Node, Java, Go) into frames.

Only the exception type, message and frames (file, line, function) are kept;
everything else in the input is dropped. Frames come back outermost first and
innermost last, whatever order the language prints them in.
"""

import re

MAX_FRAMES = 200
_MAX_LINES = 50_000
_MAX_LINE_CHARS = 2_000

_PYTHON = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<fn>\S+))?')
_NODE = re.compile(r"^\s*at (?:(?P<fn>.+?) \()?(?P<file>(?:[A-Za-z]:)?[^():]+?):(?P<line>\d+):\d+\)?\s*$")
_JAVA = re.compile(r"^\s*at (?P<fn>[\w$.<>/]+)\((?P<file>[\w$.\-]+\.(?:java|kt|scala|groovy)):(?P<line>\d+)\)")
_GO_FILE = re.compile(r"^\s+(?P<file>(?:[A-Za-z]:)?[^\s:]+\.go):(?P<line>\d+)")
_GO_FUNC = re.compile(r"^\S[^\s]*\)$")
_EXCEPTION = re.compile(r"^(?P<type>[A-Za-z_][\w.$]*):\s?(?P<value>.*)$")

_LIBRARY_PATHS = (
    "site-packages", "node_modules", "dist-packages", "/usr/lib/", "/usr/local/lib/python",
    "/usr/local/go/src/", "/usr/lib/go", "<frozen ",
)
_LIBRARY_JAVA_PREFIXES = ("java.", "javax.", "jdk.", "sun.", "com.sun.")


def _in_app(file: str, function: str | None, style: str) -> bool:
    if style == "java":
        name = (function or "").split("/")[-1]
        return not name.startswith(_LIBRARY_JAVA_PREFIXES)
    normalized = file.replace("\\", "/")
    return not any(marker in normalized for marker in _LIBRARY_PATHS)


def parse_stack_trace(text: str) -> dict | None:
    """Returns None when no frame is found, never a half-filled result."""
    frames: list[dict] = []
    style = ""
    candidates: list[tuple[int, str, str]] = []  # (frame count when seen, type, value)
    go_function: str | None = None

    for number, line in enumerate(text.splitlines()):
        if number >= _MAX_LINES:
            break
        if len(line) > _MAX_LINE_CHARS:
            continue

        for name, pattern in (("python", _PYTHON), ("java", _JAVA), ("node", _NODE)):
            match = pattern.match(line)
            if match:
                function = match.groupdict().get("fn") or None
                style = style or name
                frames.append(
                    {
                        "file": match["file"],
                        "line": int(match["line"]),
                        "function": function,
                        "in_app": _in_app(match["file"], function, name),
                        "_style": name,
                    }
                )
                break
        else:
            go = _GO_FILE.match(line)
            if go and go_function is not None:
                style = style or "go"
                frames.append(
                    {
                        "file": go["file"],
                        "line": int(go["line"]),
                        "function": go_function,
                        "in_app": _in_app(go["file"], go_function, "go"),
                        "_style": "go",
                    }
                )
                go_function = None
            elif not line[:1].isspace() and _GO_FUNC.match(line):
                go_function = line.rsplit("(", 1)[0]
            elif not line[:1].isspace():
                exception = _EXCEPTION.match(line)
                if exception:
                    candidates.append((len(frames), exception["type"], exception["value"].strip()))

    if not frames:
        return None

    if style != "python":
        frames.reverse()  # node, java and go print the innermost frame first
    frames = frames[-MAX_FRAMES:]
    for frame in frames:
        del frame["_style"]

    if style == "python":
        # Python prints the exception after the frames; the last one is the outermost.
        after = [c for c in candidates if c[0] > 0]
        chosen = after[-1] if after else None
    else:
        before = [c for c in candidates if c[0] == 0]
        chosen = before[0] if before else (candidates[0] if candidates else None)

    return {
        "exception_type": chosen[1] if chosen else "Error",
        "exception_value": chosen[2] if chosen else "",
        "frames": frames,
    }
