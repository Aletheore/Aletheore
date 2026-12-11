"""Parse a pasted stack trace (Python, Node, Java, Go, pytest) into frames.

Only the exception type, message and frames (file, line, function) are kept;
everything else in the input is dropped. Frames come back outermost first and
innermost last, whatever order the language prints them in.
"""

import re
from urllib.parse import unquote

MAX_FRAMES = 200
_MAX_LINES = 50_000
_MAX_LINE_CHARS = 2_000

_PYTHON = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<fn>\S+))?')
_NODE = re.compile(
    r"^\s*at (?:(?P<fn>.+?) \()?(?P<file>(?:file://)?(?:/?[A-Za-z]:)?[^():]+?):(?P<line>\d+):\d+\)?\s*$"
)
_JAVA = re.compile(r"^\s*at (?P<fn>[\w$.<>/]+)\((?P<file>[\w$.\-]+\.(?:java|kt|scala|groovy)):(?P<line>\d+)\)")
_GO_FILE = re.compile(r"^\s+(?P<file>(?:[A-Za-z]:)?[^\s:]+\.go):(?P<line>\d+)")
_GO_FUNC = re.compile(r"^[^\s\[].*\)$")
_GO_GOROUTINE = re.compile(r"^goroutine \d+ (?:gp=\S+ m=\S+ mp=\S+ )?\[(?P<state>[^\]]*)\]:")
_GO_NAME = re.compile(r"[\w./*()\[\]\-]+")  # a Go function name has no spaces: "main.(*Server).Handle"
_GO_NOT_FUNC = ("goroutine ", "panic:", "created by ", "exit status", "fatal error", "Traceback")
_PYTEST_FRAME = re.compile(r"^(?P<file>[^\s:][^:]*\.py):(?P<line>\d+): ?(?P<rest>.*)$")
_PYTEST_IN = re.compile(r"^in (?P<fn>\S+)$")
_PYTEST_FOOTER = re.compile(r"^[A-Za-z_][\w.]*$")
_PYTEST_E = re.compile(r"^E\s+(?P<type>[A-Za-z_][\w.]*)(?::\s?(?P<value>.*))?$")
_EXCEPTION = re.compile(
    r'^(?:Exception in thread "[^"]*" )?(?P<type>fatal error|[A-Za-z_][\w.$]*)(?::(?:\s(?P<value>.*)|$)|$)'
)
_JAVA_BARE = re.compile(r"^(?:Exception in thread \"[^\"]*\" )?(?P<type>[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)+(?:Exception|Error|Throwable))$")
_PREFIXED = re.compile(r"^\s*\| ?(.*)$")  # python exception-group boxes: "  |   File ..."

_LIBRARY_MARKERS = (
    "site-packages", "dist-packages", "node_modules", "/libexec/src/", "/go/src/", "/pkg/mod/",
    "<frozen ", "Python.framework",
)
_LIBRARY_PATTERNS = (re.compile(r"(^|/)lib/python\d"), re.compile(r"(^|/)usr/(local/)?lib/"), re.compile(r"^node:"))
_LIBRARY_JAVA_PREFIXES = ("java.", "javax.", "jdk.", "sun.", "com.sun.")


_LOG_PREFIX = re.compile(
    r"^(?:(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?|\d{2}:\d{2}:\d{2}(?:[.,]\d+)?) ?"
    r"|\[[^\]\n]{1,60}\] ?"
    r"|(?:TRACE|DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL|FATAL)\b:? ?"
    r"|[\w.\-]+\[[\w.\-]+\]: ?"
    r"|[\w.\-]+ +\| ?)+"
)


def _unescape(text: str) -> str:
    """A trace pasted from a JSON log field: one line with literal \\n and \\"."""
    if "\n" in text or "\\n" not in text:
        return text
    try:
        import json

        decoded = json.loads('"' + text.strip().strip('"') + '"')
        return decoded if isinstance(decoded, str) else text
    except ValueError:
        return text.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"')


def _strip_log_prefix(lines: list[str]) -> list[str]:
    """Remove a shared per-line log prefix (timestamp, level, `app[web.1]:`) when most lines carry one."""
    filled = [line for line in lines if line.strip()]
    prefixed = [line for line in filled if _LOG_PREFIX.match(line)]
    if len(filled) < 2 or len(prefixed) * 10 < len(filled) * 6:
        return lines
    return [_LOG_PREFIX.sub("", line, count=1) for line in lines]


def _is_library(file: str) -> bool:
    normalized = file.replace("\\", "/")
    return any(m in normalized for m in _LIBRARY_MARKERS) or any(p.search(normalized) for p in _LIBRARY_PATTERNS)


def _in_app(file: str, function: str | None, style: str) -> bool:
    if style == "java":
        name = (function or "").split("/")[-1]
        return not name.startswith(_LIBRARY_JAVA_PREFIXES)
    return not _is_library(file)


def _clean_node_path(raw: str) -> str:
    path = raw
    if path.startswith("file://"):
        path = unquote(path[len("file://"):])
        if re.match(r"^/[A-Za-z]:", path):
            path = path[1:]
    return path


_SEPARATOR = re.compile(
    r"^\s*(?:The above exception was the direct cause of the following exception:"
    r"|During handling of the above exception, another exception occurred:)\s*$"
)
_CAUSE_PREFIX = re.compile(r"^\s*(?:Caused by: |\[cause\]: )(?P<rest>.*)$")


def parse_stack_trace(text: str) -> dict | None:
    """Returns None when no frame is found, never a half-filled result.

    A chained exception (Python "direct cause", Java `Caused by:`, Node `[cause]:`) is split into
    segments: `frames` and the exception fields describe the exception that was finally raised, and
    `causes` lists the earlier ones, each with its own frames.
    """
    frames: list[dict] = []
    style = ""
    segment = 0
    cause_segments: set[int] = set()  # segments introduced by a Java/Node "cause" line
    candidates: list[tuple[int, int, str, str]] = []  # (segment, frames in segment when seen, type, value)
    pytest_error: tuple[str, str] | None = None
    go_function: str | None = None
    go_group = -1
    go_running: set[int] = set()

    def frames_in(seg: int) -> int:
        return sum(1 for f in frames if f["_seg"] == seg)

    for number, line in enumerate(_strip_log_prefix(_unescape(text).splitlines())):
        if number >= _MAX_LINES:
            break
        if len(line) > _MAX_LINE_CHARS:
            continue
        boxed = _PREFIXED.match(line)
        if boxed:
            line = boxed.group(1)
        header = _GO_GOROUTINE.match(line)
        if header or line.startswith("runtime stack:"):
            go_group += 1
            go_function = None
            if header and header["state"].startswith("running"):
                go_running.add(go_group)
            continue
        if _SEPARATOR.match(line):
            segment += 1
            continue
        cause = _CAUSE_PREFIX.match(line)
        if cause:
            segment += 1
            cause_segments.add(segment)
            line = cause["rest"]

        for name, pattern in (("python", _PYTHON), ("java", _JAVA), ("node", _NODE)):
            match = pattern.match(line)
            if match:
                function = match.groupdict().get("fn") or None
                file = _clean_node_path(match["file"]) if name == "node" else match["file"]
                style = style or name
                frames.append(
                    {"file": file, "line": int(match["line"]), "function": function,
                     "in_app": _in_app(file, function, name), "_style": name, "_seg": segment}
                )
                break
        else:
            go = _GO_FILE.match(line)
            pytest = _PYTEST_FRAME.match(line)
            e_line = _PYTEST_E.match(line)
            if go and go_function is not None:
                style = style or "go"
                frames.append(
                    {"file": go["file"], "line": int(go["line"]), "function": go_function,
                     "in_app": _in_app(go["file"], go_function, "go"), "_style": "go", "_group": go_group, "_seg": segment}
                )
                go_function = None
            elif pytest and (_PYTEST_IN.match(pytest["rest"]) or not pytest["rest"] or _PYTEST_FOOTER.match(pytest["rest"])):
                in_fn = _PYTEST_IN.match(pytest["rest"])
                style = style or "pytest"
                frames.append(
                    {"file": pytest["file"], "line": int(pytest["line"]), "function": in_fn["fn"] if in_fn else None,
                     "in_app": _in_app(pytest["file"], None, "pytest"), "_style": "pytest", "_seg": segment}
                )
            elif e_line and pytest_error is None and not line[:1].isspace():
                pytest_error = (e_line["type"], (e_line["value"] or "").strip())
            elif (not line[:1].isspace() and not line.startswith(_GO_NOT_FUNC) and _GO_FUNC.match(line)
                  and _GO_NAME.fullmatch(line.rsplit("(", 1)[0])):
                go_function = line.rsplit("(", 1)[0]
            elif not line[:1].isspace() or cause:
                exception = _EXCEPTION.match(line.lstrip() if cause else line) or _JAVA_BARE.match(line)
                if exception:
                    value = (exception.groupdict().get("value") or "").strip()
                    candidates.append((segment, frames_in(segment), exception["type"], value))

    if not frames:
        return None

    if style == "go" and go_running:
        keep = min(go_running)  # the goroutine that was running when it crashed
        frames = [f for f in frames if f.get("_group") == keep] or frames

    # The exception finally raised: the last segment for Python (causes print first), the first for Java and Node.
    segments = sorted({f["_seg"] for f in frames})
    main_segment = segments[-1] if style == "python" else segments[0]

    def finish(seg_frames: list[dict]) -> list[dict]:
        ordered = list(reversed(seg_frames)) if style not in ("python", "pytest") else list(seg_frames)
        ordered = ordered[-MAX_FRAMES:]
        return [{k: v for k, v in f.items() if not k.startswith("_")} for f in ordered]

    def pick(seg: int) -> tuple[str, str] | None:
        mine = [c for c in candidates if c[0] == seg]
        if style == "pytest" and pytest_error is not None:
            return pytest_error
        if style in ("python", "pytest"):
            after = [c for c in mine if c[1] > 0]
            if "Exception Group Traceback" in text:
                return (after[0][2], after[0][3]) if after else None  # the group, not its sub-exceptions
            return (after[-1][2], after[-1][3]) if after else None
        before = [c for c in mine if c[1] == 0]
        preferred = [c for c in before if c[2] in ("panic", "fatal error")]
        chosen = preferred[0] if preferred else (before[0] if before else (mine[0] if mine else None))
        return (chosen[2], chosen[3]) if chosen else None

    main_frames = [f for f in frames if f["_seg"] == main_segment]
    picked = pick(main_segment)
    result = {
        "exception_type": picked[0] if picked else "Error",
        "exception_value": picked[1] if picked else "",
        "frames": finish(main_frames),
    }
    causes = []
    for seg in segments:
        if seg == main_segment:
            continue
        cause_pick = pick(seg)
        causes.append(
            {
                "exception_type": cause_pick[0] if cause_pick else "Error",
                "exception_value": cause_pick[1] if cause_pick else "",
                "frames": finish([f for f in frames if f["_seg"] == seg]),
            }
        )
    if style == "python":
        causes.reverse()  # nearest cause first, as for Java and Node
    if causes:
        result["causes"] = causes
    return result
