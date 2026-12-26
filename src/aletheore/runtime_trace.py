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
_NODE_WITH_NAME = re.compile(r"^\s*at (?P<fn>.+?) \((?P<file>.+?):(?P<line>\d+)(?::\d+)?\)\s*$")
_NODE_BARE = re.compile(r"^\s*at (?P<file>\S.*?):(?P<line>\d+)(?::\d+)?\s*$")


class _NodeMatcher:
    """V8 frames: `at fn (path:line:col)` or `at path:line:col`; the path may hold spaces and parentheses."""

    @staticmethod
    def match(line: str):
        return _NODE_WITH_NAME.match(line) or _NODE_BARE.match(line)


_NODE = _NodeMatcher()
_JAVA = re.compile(r"^\s*at (?P<fn>[\w$.<>/-]+)\((?P<file>[\w$.\-]+\.(?:java|kt|scala|groovy)):(?P<line>\d+)\)")
_GO_FILE = re.compile(r"^\s+(?P<file>(?:[A-Za-z]:)?[^\s:]+\.go):(?P<line>\d+)")
_GO_FUNC = re.compile(r"^[^\s\[].*\)$")
_GO_GOROUTINE = re.compile(r"^goroutine \d+ (?:gp=\S+ m=\S+ mp=\S+ )?\[(?P<state>[^\]]*)\]:")
_GO_NAME = re.compile(r"[\w./*()\[\]\-]+")  # a Go function name has no spaces: "main.(*Server).Handle"
_GO_NOT_FUNC = ("goroutine ", "panic:", "created by ", "exit status", "fatal error", "Traceback")
_PYTEST_FRAME = re.compile(r"^(?P<file>(?:[A-Za-z]:)?[^\s:][^:]*\.py):(?P<line>\d+): ?(?P<rest>.*)$")
_PYTEST_IN = re.compile(r"^in (?P<fn>\S+)$")
_PYTEST_FOOTER = re.compile(r"^[A-Za-z_][\w.]*$")
_PYTEST_E = re.compile(r"^E\s+(?P<type>[A-Za-z_][\w.]*)(?::\s?(?P<value>.*))?$")
_EXCEPTION = re.compile(
    r'^(?:Exception in thread "[^"]*" )?(?P<type>fatal error|[A-Za-z_][\w.$]*)(?::(?:\s(?P<value>.*)|$)|$)'
)
_JAVA_BARE = re.compile(r"^(?:Exception in thread \"[^\"]*\" )?(?P<type>[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)+(?:Exception|Error|Throwable))$")
_RUBY_HEADER = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:]+\.rb):(?P<line>\d+):in [`'](?P<fn>[^'`]*)': (?P<msg>.*?) \((?P<type>[\w:]+)\)\s*$"
)
_RUBY_FROM = re.compile(r"^\s*from (?P<file>(?:[A-Za-z]:)?[^\s:]+\.rb):(?P<line>\d+):in [`'](?P<fn>[^'`]*)'")
_PHP_HEAD = re.compile(
    r"^(?:PHP )?(?:Fatal error|Parse error|Warning):\s+Uncaught (?P<type>[\w\\]+): (?P<msg>.*) in (?P<file>.+?):(?P<line>\d+)\s*$"
)
_PHP_NEXT = re.compile(r"^Next (?P<type>[\w\\]+): (?P<msg>.*) in (?P<file>.+?):(?P<line>\d+)\s*$")
_PHP_FRAME = re.compile(r"^#(?P<n>\d+) (?:(?P<file>.+?)\((?P<line>\d+)\)|\[internal function\]): (?P<call>.*)$")
_PHP_CALLEE = re.compile(r"^(?P<fn>\{closure[^}]*\}|[^(]+)\(")
_NODE_PREAMBLE = re.compile(r"^(?P<file>(?:file://)?(?:/?[A-Za-z]:)?[^\s:()][^:()]*\.(?:c|m)?[jt]sx?):(?P<line>\d+)$")
_CARET_LINE = re.compile(r"^[\^~\s]+$")
_PREFIXED = re.compile(r"^\s*\| ?(.*)$")  # python exception-group boxes: "  |   File ..."

_LIBRARY_MARKERS = (
    "site-packages", "dist-packages", "node_modules", "/libexec/src/", "/go/src/", "/pkg/mod/",
    "<frozen ", "Python.framework", "/gems/", "/lib/ruby/",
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


_ESCAPE = re.compile(r'\\(n|r|t|"|\\)')
_ESCAPED = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


def _frame_lines(text: str) -> int:
    return sum(
        1 for line in text.splitlines()
        if _PYTHON.match(line) or _JAVA.match(line) or _NODE.match(line) or _RUBY_FROM.match(line)
        or _GO_FILE.match(line) or _PHP_FRAME.match(line) or _RUBY_HEADER.match(line)
        or (_PYTEST_FRAME.match(line) and _PYTEST_IN.match(_PYTEST_FRAME.match(line)["rest"]))
    )


def _decode_escaped_line(line: str) -> str:
    """One line holding a JSON-escaped trace, alone, as a quoted value, or inside a JSON log object."""
    import json

    stripped = line.strip()
    if stripped.startswith("{"):
        try:
            strings: list[str] = []

            def collect(value):
                if isinstance(value, str):
                    strings.append(value)
                elif isinstance(value, dict):
                    for item in value.values():
                        collect(item)
                elif isinstance(value, list):
                    for item in value:
                        collect(item)

            collect(json.loads(stripped))
            with_breaks = [v for v in strings if "\n" in v]
            if with_breaks:
                # the field that reads as a stack: most frame-shaped lines, then the longest
                return max(with_breaks, key=lambda v: (_frame_lines(v), len(v)))
        except ValueError:
            pass
    body = stripped[1:-1] if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"' else line
    try:
        decoded = json.loads('"' + body + '"')
        if isinstance(decoded, str):
            return decoded
    except ValueError:
        pass
    return _ESCAPE.sub(lambda m: _ESCAPED[m.group(1)], body)  # one pass, so `\\\\n` stays a backslash and an n


def _unescape(text: str) -> str:
    """A trace pasted from a JSON log field has literal \\n instead of line breaks. Each real line that carries
    them is decoded on its own, so a log with real line breaks around an escaped trace still reads."""
    if "\\n" not in text:
        return text
    return "\n".join(_decode_escaped_line(line) if "\\n" in line else line for line in text.split("\n"))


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
        path = path[len("file://"):]
        if path.lower().startswith("localhost/"):
            path = path[len("localhost"):]
        path = unquote(path)
        if re.match(r"^/[A-Za-z]:", path):
            path = path[1:]
    return path


def _php_callee(call: str) -> str | None:
    """`Billing->apply(-5)` is `Billing->apply`; `{closure:run():3}(1)` is `{closure:run():3}`."""
    match = _PHP_CALLEE.match(call.strip())
    return match["fn"].strip() if match else None


def _parse_php(lines: list[str]) -> dict | None:
    """PHP's uncaught-exception report. A frame line `#0 file(2): step()` is a call at file:2 of step(), made
    from inside the *next* frame's function, so each location is paired with the function after it."""
    blocks: list[dict] = []
    seen: set[tuple] = set()
    skipping = False
    for raw in lines:
        line = raw.rstrip()
        head = _PHP_HEAD.match(line) or _PHP_NEXT.match(line)
        if head:
            key = (head["type"], head["msg"], head["file"], head["line"])
            skipping = key in seen  # PHP prints the report twice: to the log, then to the display
            seen.add(key)
            if not skipping:
                blocks.append({"type": head["type"], "msg": head["msg"], "file": head["file"], "line": int(head["line"]), "calls": []})
            continue
        frame = _PHP_FRAME.match(line)
        if frame and blocks and not skipping:
            location = (frame["file"], int(frame["line"])) if frame["file"] else None
            blocks[-1]["calls"].append((location, _php_callee(frame["call"])))
    if not blocks:
        return None

    def block_frames(block: dict) -> list[dict]:
        calls = block["calls"]
        # where it was thrown; the callee #0 names it only when the throw was in user code, not in a builtin it called
        first = calls[0][1] if calls else None
        out = [{"file": block["file"], "line": block["line"], "function": first, "name_uncertain": True}]
        for i, (location, _callee) in enumerate(calls):
            if location is None:
                continue
            caller = calls[i + 1][1] if i + 1 < len(calls) else None
            out.append({"file": location[0], "line": location[1], "function": caller})
        for frame in out:
            frame["in_app"] = "/vendor/" not in frame["file"].replace("\\", "/")
        return out  # innermost first

    ordered = [{"exception_type": b["type"], "exception_value": b["msg"], "frames": list(reversed(block_frames(b)))} for b in blocks]
    main = ordered[-1]  # PHP prints the earlier exceptions first and `Next ...` for the one finally thrown
    result = {"exception_type": main["exception_type"], "exception_value": main["exception_value"], "frames": main["frames"]}
    causes = list(reversed(ordered[:-1]))
    if causes:
        result["causes"] = causes
    return result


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
    prepared = _strip_log_prefix(_unescape(text).splitlines())
    if any("Stack trace:" in line for line in prepared) and any(_PHP_HEAD.match(line) for line in prepared):
        php = _parse_php(prepared)
        if php is not None:
            return php
    frames: list[dict] = []
    style = ""
    segment = 0
    cause_segments: set[int] = set()  # segments introduced by a Java/Node "cause" line
    candidates: list[tuple[int, int, str, str]] = []  # (segment, frames in segment when seen, type, value)
    pytest_error: tuple[str, str] | None = None
    go_function: str | None = None
    go_group = -1
    go_running: set[int] = set()

    awaiting_source: dict | None = None  # a frame whose printed source line should follow
    awaiting_blank_ok = False
    pending_gt: str | None = None  # pytest's `>` source line, printed before the footer that names its frame
    node_preamble: tuple[str, int, str] | None = None
    preamble_candidate: tuple[str, int] | None = None

    def frames_in(seg: int) -> int:
        return sum(1 for f in frames if f["_seg"] == seg)

    for number, line in enumerate(prepared):
        if number >= _MAX_LINES:
            break
        if len(line) > _MAX_LINE_CHARS:
            continue
        boxed = _PREFIXED.match(line)
        if boxed:
            line = boxed.group(1)
        stripped = line.strip()
        if awaiting_source is not None:
            if not stripped and awaiting_blank_ok:
                continue
            if (line[:1].isspace() and stripped and not _CARET_LINE.match(stripped) and not _PYTHON.match(line)
                    and not _RUBY_FROM.match(line) and not _NODE.match(line) and not _PYTEST_FRAME.match(line)
                    and not _PYTEST_E.match(stripped)):
                awaiting_source["source"] = stripped
            awaiting_source = None
        if preamble_candidate is not None:
            if line[:1].isspace() and stripped and not _CARET_LINE.match(stripped) and not _NODE.match(line):
                node_preamble = (*preamble_candidate, stripped)
            preamble_candidate = None
        gt = re.match(r"^>\s+(.*\S)\s*$", line)
        if gt:
            pending_gt = gt.group(1)
        preamble = _NODE_PREAMBLE.match(line) if node_preamble is None and not frames else None
        if preamble:
            preamble_candidate = (_clean_node_path(preamble["file"]), int(preamble["line"]))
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

        ruby = _RUBY_HEADER.match(line)
        if ruby:
            if any(f["_style"] == "ruby" for f in frames):
                segment += 1  # a later header is the cause of the first
            style = style or "ruby"
            frames.append({"file": ruby["file"], "line": int(ruby["line"]), "function": ruby["fn"] or None,
                           "in_app": _in_app(ruby["file"], None, "ruby"), "_style": "ruby", "_seg": segment})
            candidates.append((segment, 0, ruby["type"], ruby["msg"].strip()))
            awaiting_source, awaiting_blank_ok = frames[-1], True
            continue
        ruby_from = _RUBY_FROM.match(line)
        if ruby_from:
            style = style or "ruby"
            frames.append({"file": ruby_from["file"], "line": int(ruby_from["line"]), "function": ruby_from["fn"] or None,
                           "in_app": _in_app(ruby_from["file"], None, "ruby"), "_style": "ruby", "_seg": segment})
            continue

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
                if name == "python":
                    awaiting_source, awaiting_blank_ok = frames[-1], False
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
                if pending_gt:
                    frames[-1]["source"], pending_gt = pending_gt, None
                elif in_fn:
                    awaiting_source, awaiting_blank_ok = frames[-1], False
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

    if node_preamble is not None:
        for f in frames:
            if f["_style"] == "node" and f["line"] == node_preamble[1] and f["file"].replace("\\", "/").endswith(node_preamble[0].replace("\\", "/").split("/")[-1]):
                f.setdefault("source", node_preamble[2])
                break  # the first frame, in print order, is the one that raised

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
            # The first line after the last frame is the exception. A message can go on for more lines, and
            # those can look like one too (pydantic prints each field name on a line of its own).
            first = next((c for c in after if c[1] == after[-1][1]), None)
            return (first[2], first[3]) if first else None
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
