"""Parse a pasted stack trace (Python, Node, Java, Go, Rust, Ruby, PHP, .NET, pytest) into frames.

Only the exception type, message and frames (file, line, function) are kept;
everything else in the input is dropped. Frames come back outermost first and
innermost last, whatever order the language prints them in.
"""

import re
import unicodedata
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
_RUST_FUNC = re.compile(r"^ *\d+: +(?:0x[0-9a-fA-F]+ +- +)?(?P<fn>\S.*)$")
_RUST_INLINE_FUNC = re.compile(r"^ +(?P<fn>\S.*)$")
_RUST_HASH = re.compile(r"::h[0-9a-fA-F]{8,16}$")
_RUST_CRATE_ID = re.compile(r"\w\[[0-9a-fA-F]+\]")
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
# `at App.Service.Run(String x) in /src/Service.cs:line 42`; without debug symbols .NET prints no `in ...`.
# A `yield` method prints as `App.Service.Read()+MoveNext()`.
_DOTNET_FRAME = re.compile(r"^\s*at (?P<fn>[^\s(\\][^(\\]*)\([^)\\]*\)(?:\+MoveNext\(\))? in (?P<file>\S.*):line (?P<line>\d+)\s*$")
# An async method, lambda or iterator can carry the name of its state machine: `App.Service.<RunAsync>d__5.MoveNext`
# (there `-` stands for a dot: `<-ctor>`, `<App-IJob-Run>`)
_DOTNET_ASYNC = re.compile(r"<([\w-]+|<Main>\$|<(?:[\w-]+|<Main>\$)>[bg]__[\w|]+)>d(?:__\d+)?(?:`[^.]*)?\.MoveNext$")
# A dotted name, or a bare one that ends in Exception; `FaultException`1[App.Fault]` is a generic one
_DOTNET_GENERIC = r"(?:`\d+(?:\[\S{0,300}\])?)?"
_DOTNET_CODE = r"(?: \([^()]{1,40}\))?"  # an error code: `(0x80004005)`
_DOTNET_TYPE = rf"(?:(?:[A-Za-z_]\w*[.+])+\w+|\w*Exception){_DOTNET_GENERIC}"
_DOTNET_MESSAGE = r"(?: ?:\s?(?P<value>.*)|$)"  # test runners print ` : `
_DOTNET_HEAD = re.compile(rf"^\s*(?P<fatal>Unhandled [Ee]xception[.:] )?(?P<type>{_DOTNET_TYPE}){_DOTNET_CODE}{_DOTNET_MESSAGE}")
_BLAZOR_EXCEPTION = "Microsoft.JSInterop.JSException: "
_JS_ERROR = re.compile(r"\s*(?:\[[^\]]*\]\s*)*(?:Uncaught (?:\(in promise\) )?)?\w*Error(?: \[\w+\])?: ")
_DOTNET_LOGGED = re.compile(  # after other text, as in `Error: System.Exception: x`
    rf"(?<![\w.+])(?P<type>(?:(?:[A-Za-z_]\w*[.+])+\w*|\w+)Exception{_DOTNET_GENERIC}){_DOTNET_CODE}: (?P<value>.*)$"
)
_DOTNET_INNER = re.compile(rf" ?---> (?:\(Inner Exception #(\d+)\) )?(?={_DOTNET_TYPE}{_DOTNET_CODE}(?::| --->|$))")
_DOTNET_UNLOCATED = re.compile(r"^\s*at [^\s(][^(]*\([^)]*\)(?:\+MoveNext\(\))?$")
_DOTNET_INNER_END = "--- End of inner exception stack trace ---"
_NODE_PREAMBLE = re.compile(r"^(?P<file>(?:file://)?(?:/?[A-Za-z]:)?[^\s:()][^:()]*\.(?:c|m)?[jt]sx?):(?P<line>\d+)$")
_CARET_LINE = re.compile(r"^[\^~\s]+$")
_PREFIXED = re.compile(r"^\s*\| ?(.*)$")  # python exception-group boxes: "  |   File ..."

_LIBRARY_MARKERS = (
    "site-packages", "dist-packages", "node_modules", "/libexec/src/", "/go/src/", "/pkg/mod/",
    "<frozen ", "Python.framework", "/gems/", "/lib/ruby/",
)
_LIBRARY_PATTERNS = (re.compile(r"(^|/)lib/python\d"), re.compile(r"(^|/)usr/(local/)?lib/"), re.compile(r"^node:"))
_LIBRARY_DOTNET_PREFIXES = ("System.", "Microsoft.")
_LIBRARY_JAVA_PREFIXES = ("java.", "javax.", "jdk.", "sun.", "com.sun.")
_CSHARP_MARKS_AND_CONNECTORS = ("Mn", "Mc", "Pc")


def _csharp_match_text(function: str) -> str:
    r"""Use a \w character absent from the compiler delimiters, keeping offsets into the original spelling."""
    if function.isascii() or "<" not in function:
        return function
    return "".join("q" if not c.isascii() and unicodedata.category(c) in _CSHARP_MARKS_AND_CONNECTORS else c for c in function)


_LOG_PREFIX = re.compile(
    r"^(?:(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?|\d{2}:\d{2}:\d{2}(?:[.,]\d+)?) ?"
    r"|\[[^\]\n]{1,60}\] ?"
    r"|(?:TRACE|DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL|FATAL)\b:? ?"
    r"|[\w.\-]+\[[\w.\-]+\]: ?"
    r"|[\w.\-]+ +\| ?)+"
)


_ESCAPE = re.compile(r'\\(n|r|t|"|\\)')
_ESCAPED = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


def _rust_symbol(text: str) -> str | None:
    """`app::run`, `<app::Foo as app::Bar>::run`; None for other text. Only `<...>` can hold spaces and other punctuation,
    unlike an error message or a tracing span, which prints the logged values after its name."""
    depth, previous = 0, ""
    for char in text:
        if char == "<":
            depth += 1
        elif char == ">" and previous not in ("-", "."):  # older compilers print `->` as `.>`
            depth -= 1
        elif depth == 0 and not (char.isalnum() or char in "_$:&{}[]#." or ("a" + char).isidentifier()):
            return None
        if depth < 0 or (char == "=" and previous != " "):  # `Fn<(), Output = i32>` is a type, `<token=secret>` is not
            return None
        previous = char
    if depth != 0:
        return None
    return text if _RUST_CRATE_ID.search(text) else _RUST_HASH.sub("", text)


def _frame_lines(text: str) -> int:
    return sum(
        1 for line in text.splitlines()
        if _PYTHON.match(line) or _JAVA.match(line) or _NODE.match(line) or _RUBY_FROM.match(line)
        or _GO_FILE.match(line) or _PHP_FRAME.match(line) or _RUBY_HEADER.match(line)
        or (_PYTEST_FRAME.match(line) and _PYTEST_IN.match(_PYTEST_FRAME.match(line)["rest"]))
    )


def _is_dotnet_frame(line: str) -> bool:
    line = line.rstrip().removesuffix("<---")
    return len(line) <= _MAX_LINE_CHARS and line.count(":line ") == 1 and _DOTNET_FRAME.match(line) is not None


def _dotnet_frame_lines(text: str) -> int:
    return sum(map(_is_dotnet_frame, text.splitlines()))


def _decode_escaped_line(line: str, frame_lines=_frame_lines) -> str:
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
                return max(with_breaks, key=lambda v: (frame_lines(v), len(v)))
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


def _unescape(text: str, frame_lines=_frame_lines) -> str:
    """A trace pasted from a JSON log field has literal \\n instead of line breaks. Each real line that carries
    them is decoded on its own, so a log with real line breaks around an escaped trace still reads."""
    if "\\n" not in text:
        return text
    return "\n".join(_decode_escaped_line(line, frame_lines) if "\\n" in line else line for line in text.split("\n"))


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
    if style == "dotnet" and file.startswith("/_/") and (function or "").startswith(_LIBRARY_DOTNET_PREFIXES):
        return False  # the namespace alone is no proof: apps put their own helpers in Microsoft.Extensions.*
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


def _dotnet_header(line: str) -> tuple[int, re.Match | None]:
    """The exception a line names. Of several before the frames the best rank wins: `Unhandled exception.` (4), a line
    that opens with an exception (3), one that has it after other text (2), any other dotted name (1), often a logger's
    category."""
    whole = _DOTNET_HEAD.match(line)
    if whole and whole["fatal"]:
        return 4, whole
    if whole and whole["type"].split("`")[0].endswith("Exception"):
        return 3, whole
    logged = _DOTNET_LOGGED.search(line) if "Exception: " in line or "): " in line else None
    return (2, logged) if logged else (1, whole)


def _parse_dotnet(lines: list[str]) -> dict | None:
    """.NET's `Exception.ToString()`. An inner exception (`--->`) is printed whole, frames included, before the
    frames of the exception that wraps it, so the exceptions still waiting for their frames are kept on a stack.
    One without a located frame keeps its type and message: a cause thrown by the framework often has none.
    Older versions print the first exception of an AggregateException again as `(Inner Exception #0)`: that is left out."""
    blocks: list[dict] = []
    waiting: list[dict] = []
    located = False  # some exception has a frame with a location
    started = False  # the outermost exception's own frames have begun, with a location or without
    header_rank = 0
    # every `--->` after a message is closed by this line; without one, the arrow is part of the message
    closed = any(line.strip().startswith(_DOTNET_INNER_END) for line in lines[:_MAX_LINES])

    def begin(type_: str, value: str | None, index: str | None = None) -> None:
        waiting.append({"exception_type": type_, "exception_value": (value or "").strip()[:_MAX_LINE_CHARS], "frames": [],
                        "_listed": index is not None, "_repeated": index == "0" or bool(waiting and waiting[-1]["_repeated"])})
        blocks.append(waiting[-1])

    for line in lines[:_MAX_LINES]:
        line = line.rstrip()
        # `<---` closes one exception in the list an AggregateException prints
        listed_end = line.endswith("<---") and (
            "---> (Inner Exception #" in line or line.strip() == _DOTNET_INNER_END + "<---" or bool(waiting and waiting[-1]["_listed"])
        )
        if listed_end:
            line = line[:-len("<---")]
        frame = _DOTNET_FRAME.match(line) if len(line) <= _MAX_LINE_CHARS else None
        if frame:
            if not waiting:
                begin("Error", "")
            function = frame["fn"]
            if function.endswith(".MoveNext"):
                # The state machine name and its optional arity cannot cross the preceding dot.
                start = function.rfind(".", 0, -len(".MoveNext")) + 1
                generated = _DOTNET_ASYNC.search(_csharp_match_text(function), start)
                if generated:
                    method = function[generated.start(1):generated.end(1)]
                    function = function[:generated.start()] + method.replace("-", ".")
            waiting[-1]["frames"].append({
                "file": frame["file"], "line": int(frame["line"]), "function": function,
                "in_app": _in_app(frame["file"], function, "dotnet"),
            })
            started = started or len(waiting) == 1
            located = True
        elif _DOTNET_UNLOCATED.match(line):
            started = started or len(waiting) == 1
        elif line.strip() == _DOTNET_INNER_END:
            if len(waiting) > 1:
                waiting.pop()
            started = started or len(waiting) == 1
        else:
            first, *inner = _DOTNET_INNER.split(line)
            if first.strip() and not closed:
                first, inner = line, []
            if started and len(waiting) == 1 and first.strip() and not first.lstrip().startswith(("at ", "---")):
                if located:
                    break  # the trace is over; the same text may hold another one
            rank, head = _dotnet_header(first)
            if head and len(waiting) == 1 and (started or rank > header_rank):
                blocks.clear()
                waiting.clear()
                started = False
            if head and not waiting:
                begin(head["type"], head["value"])
                header_rank = rank
            for index, text in zip(inner[::2], inner[1::2]):
                if not waiting:
                    begin("Error", "")
                head = _DOTNET_HEAD.match(text)
                if head:
                    begin(head["type"], head["value"], index)
        if listed_end and len(waiting) > 1 and waiting[-1]["_listed"]:
            waiting.pop()

    blocks = [b for b in blocks if not b["_repeated"]]
    if blocks and blocks[0]["exception_type"] == "Error" and not blocks[0]["frames"]:
        blocks.pop(0)  # stood in for an outer exception the text does not name
    if not any(b["frames"] for b in blocks):
        return None
    main, *causes = [
        {"exception_type": b["exception_type"], "exception_value": b["exception_value"], "frames": b["frames"][::-1][-MAX_FRAMES:]}
        for b in blocks
    ]
    return {**main, "causes": causes} if causes else main


def _is_blazor_js_error(lines: list[str]) -> bool:
    """Whether the JavaScript frames are the stack in the message of Blazor's JSException: that exception is named
    before them, and a .NET frame follows with no other exception named in between."""
    named = quoted = False
    for line in lines[:_MAX_LINES]:
        if len(line) > _MAX_LINE_CHARS:
            continue  # no frame, as in the parsers
        if not named:
            if _NODE.match(line):
                return False
            # after other text too, but not as the message of a JavaScript error: `Error: Microsoft.JSInterop...`
            before, named, _ = line.partition(_BLAZOR_EXCEPTION)
            named = bool(named) and not _JS_ERROR.fullmatch(before)
        elif _is_dotnet_frame(line):
            return quoted
        elif _dotnet_header(line)[0] > 1:
            return False
        else:
            quoted = quoted or bool(_NODE.match(line))
    return False


_SEPARATOR = re.compile(
    r"^\s*(?:The above exception was the direct cause of the following exception:"
    r"|During handling of the above exception, another exception occurred:)\s*$"
)
_CAUSE_PREFIX = re.compile(r"^\s*(?:Caused by: |\[cause\]: )(?P<rest>.*)$")


def parse_stack_trace(text: str) -> dict | None:
    """Returns None when no frame is found, never a half-filled result.

    A chained exception (Python "direct cause", Java `Caused by:`, Node `[cause]:`, .NET `--->`) is split into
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
    rust_function: str | None = None
    rust_location = False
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
        previous_rust_function, rust_function = rust_function, None
        after_rust_location, rust_location = rust_location, False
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
                if name == "node" and function is None and file.endswith(".rs"):
                    rust_location = True  # an unnumbered inline symbol can follow this location
                    function = None if previous_rust_function == "<unknown>" else previous_rust_function
                style = style or name
                frames.append(
                    {"file": file, "line": int(match["line"]), "function": function,
                     "in_app": _in_app(file, function, name), "_style": name, "_seg": segment}
                )
                if name == "python":
                    awaiting_source, awaiting_blank_ok = frames[-1], False
                break
        else:
            rust = _RUST_FUNC.match(line.rstrip())
            if rust is None and (after_rust_location or previous_rust_function):  # an inlined symbol has no number
                rust = _RUST_INLINE_FUNC.match(line.rstrip())
            if rust:
                rust_function = _rust_symbol(rust["fn"])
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

    blazor = _BLAZOR_EXCEPTION in text and all(f["_style"] == "node" for f in frames)
    if ") in " in text and ":line " in text and (not frames or blazor):  # every .NET frame has both
        pasted = prepared
        if "\\n" in text:
            # as pasted when that has whole frames: the `\\n` of a Windows path such as `C:\\src\\new` is no line break
            pasted = _strip_log_prefix(text.splitlines())
            if not any(map(_is_dotnet_frame, pasted)):
                pasted = _strip_log_prefix(_unescape(text, _dotnet_frame_lines).splitlines())
        if not frames or _is_blazor_js_error(pasted):
            return _parse_dotnet(pasted)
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
