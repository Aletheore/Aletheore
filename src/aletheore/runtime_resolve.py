"""Resolve runtime stack frames to symbols in the scanned repository.

A trace comes from the code that ran, the scan from the code on disk. When they differ, a line number
points at whatever sits there now. Three signals catch that: the function name the trace printed, the
source line a Python trace printed, and whether the file changed (after the scan, or since a commit the
caller names). Each downgrades the answer and says why; none ever raises confidence.
"""

import re
import subprocess  # nosec B404 - runs git with a literal argument list, never a shell
import unicodedata
from pathlib import Path

from aletheore.code_locator import _files_changed_since_scan, _innermost, _symbols_of
from aletheore.evidence_resolution import normalize_resolution
from aletheore.git_exec import git_executable
from aletheore.runtime_trace import _CSHARP_MARKS_AND_CONNECTORS, _csharp_match_text
from aletheore.trace_evidence.mapper import _same_file

_JVM_EXTENSIONS = (".java", ".kt", ".scala", ".groovy")
# Function names these runtimes print are exact, so a name the file does not declare means the code changed. Ruby labels a
# C-function frame with the callee (`Kernel#Integer`) at the caller's line, so there a missing name proves nothing; a name
# found elsewhere in the file still shows where the code moved. JavaScript's names are inferred by the engine, and PHP's
# innermost name may be a builtin the user's code called: both are used the same way, to relocate and never to give up.
_STRICT_NAME_EXTENSIONS = (".py", ".java", ".kt", ".scala", ".go", ".php", ".cs")
_RELOCATE_NAME_EXTENSIONS = (".rb", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")
_TRUSTED_NAME_EXTENSIONS = _STRICT_NAME_EXTENSIONS + _RELOCATE_NAME_EXTENSIONS
# Names the C# compiler makes for constructors, finalizers, accessors and operators: not in the source.
_CSHARP_COMPILER_NAME = re.compile(r"c?ctor|Finalize|(?:get|set|add|remove|op)_[^\s.()<>|`\[\]]+")
# A C# lambda carries the name of the method that holds it, `<App.IJob.Run>` for an explicit interface method
_CSHARP_LAMBDA = re.compile(r"<(?:[\w.]*\.)?(\w+)>b__\w+$")
# A lambda or local function: the member that holds it (`.ctor` too), then a local function's own name
_CSHARP_NESTED = re.compile(r"(?:[.+]<>c\w*(?:`\d+)?)?\.<(?:[\w.]*\.)?(\w+|<Main>\$)>(?:b__\w+|g__(\w+)\|\w+)(?:\[[^\]]*\])?$")
_ANONYMOUS = re.compile(r"^(<.*>|\{closure\}|lambda.*|anonymous.*|func\d+|\(anonymous.*|)$", re.IGNORECASE)


class CommitError(ValueError):
    """The commit given for the trace cannot be used."""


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


def _jvm_class_path(frame: dict) -> str | None:
    """`com.shipping.Util.label` in `Util.java` is the file `com/shipping/Util.java`."""
    file, function = frame.get("file") or "", (frame.get("function") or "").split("/")[-1]
    if not file.endswith(_JVM_EXTENSIONS) or "/" in file or "." not in function:
        return None
    klass = function.rsplit(".", 1)[0].split("$")[0]
    if not klass.endswith(file.rsplit(".", 1)[0]):
        return None
    return klass.replace(".", "/") + "." + file.rsplit(".", 1)[1]


def _is_compiler_name(frame: dict, name: str) -> bool:
    return (frame.get("file") or "").lower().endswith(".cs") and _CSHARP_COMPILER_NAME.fullmatch(name) is not None


def _source_name(symbol_name: str, frame: dict) -> str:
    """A symbol's name as the runtime prints it, without C# identifier escapes."""
    if not (frame.get("file") or "").lower().endswith(".cs"):
        return symbol_name

    def decode_escape(match: re.Match[str]) -> str:
        code_point = int(match[0][2:], 16)
        if code_point > 0x10FFFF or 0xD800 <= code_point <= 0xDFFF:
            return match[0]
        return chr(code_point)

    name = re.sub(r"\\(?:u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8})", decode_escape, symbol_name.removeprefix("@"))
    return "".join(c for c in name if unicodedata.category(c) != "Cf")  # C# drops formatting characters


def _is_csharp_identifier(name: str) -> bool:
    """The character categories of the C# specification; Python's `\\w` and `str.isidentifier` differ from them."""
    letters = ("Lu", "Ll", "Lt", "Lm", "Lo", "Nl")
    return bool(name) and (name[0] == "_" or unicodedata.category(name[0]) in letters) and all(
        unicodedata.category(c) in (*letters, "Nd", *_CSHARP_MARKS_AND_CONNECTORS) for c in name
    )


def _csharp_moved_from(frame: dict, symbol_name: str) -> str | None:
    """The label of a C# frame that cannot be in the function `symbol_name`, else None. The scan lists methods and
    constructors as functions, never accessors, operators, finalizers or local functions."""
    function = frame.get("function") or ""
    if not (frame.get("file") or "").lower().endswith(".cs"):
        return None
    # A bracketed suffix can only end at the last character and cannot contain a closing bracket.
    label = function.removesuffix("\n")
    start = label.rfind("]", 0, -1) + 1 if label.endswith("]") else label.rfind("[") + 1
    nested = _CSHARP_NESTED.search(_csharp_match_text(function), start)
    if nested:
        owner = function[:nested.start()]
        name = function[nested.start(1):nested.end(1)]
        local = function[nested.start(2):nested.end(2)] if nested[2] else None
    else:
        owner, _, name = function.rpartition(".")
        local = None
        if not _is_compiler_name(frame, name) and name != "<Main>$":  # `<Main>$` holds a file's top-level statements
            return None
    if symbol_name == name:  # source may declare a method such as `get_value`
        return None
    if name in ("ctor", "cctor") and symbol_name == re.split(r"[.+]", owner.rstrip("."))[-1].split("`")[0]:
        return None
    return local or name


def _method_name(function: str | None) -> str | None:
    """The bare method name from a runtime function label: `async Cart.sum [as total]` gives `sum`."""
    name = re.sub(r"\s*\[as [^\]]+\]", "", function or "").replace("async ", "").replace("new ", "").strip()
    name = re.split(r"[.#:]", name)[-1]
    return name if re.fullmatch(r"[A-Za-z_$][\w$]*", name) else None


def _checked_name(frame: dict) -> str | None:
    """The declared function name a frame claims, or None when it is anonymous, synthetic or untrusted."""
    if not (frame.get("file") or "").lower().endswith(_TRUSTED_NAME_EXTENSIONS):
        return None
    raw = (frame.get("function") or "").split("/")[-1]
    if frame["file"].lower().endswith(".cs"):
        generated = _CSHARP_LAMBDA.search(_csharp_match_text(raw))
        if generated:
            raw = raw[:generated.start()] + raw[generated.start(1):generated.end(1)] + raw[generated.end():]
    if "$" in raw or raw.startswith(("block in ", "rescue in ", "ensure in ")):
        return None  # lambdas, inner and anonymous classes, Ruby blocks
    raw = re.sub(r"\[[^\]]*\]", "", raw).replace("async ", "").replace("()", "").strip()
    name = re.split(r"::|->|\.|#|:", raw)[-1].strip("() *")
    valid = _is_csharp_identifier if frame["file"].lower().endswith(".cs") else re.compile(r"[A-Za-z_][\w]*").fullmatch
    if not valid(name) or _is_compiler_name(frame, name):
        return None
    if _ANONYMOUS.match(name) and not frame["file"].lower().endswith(".cs"):  # .NET prints `<Run>b__0` for a lambda
        return None
    return name


_MODIFIERS = r"(?:(?:public|private|protected|static|final|abstract|async|override|get|set|function|fun|func|def|export|const|let|var|readonly)\s+|\*\s*)*"


def _defines(name: str, lines: list[str]) -> bool:
    """A line that declares `name` as a method or property, not one that only mentions or calls it."""
    escaped = re.escape(name)
    declaration = re.compile(
        rf"^\s*def\s+(?:self\.|\w+\.)?{escaped}\b"  # Ruby, Python
        rf"|^\s*{_MODIFIERS}(?:[\w<>\[\],?]+\s+)?{escaped}\s*\([^;]*$"  # JS/TS/Java/C#/Kotlin: not a `call();` statement
        rf"|^\s*{_MODIFIERS}{escaped}\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>"  # arrow property
        rf"|^\s*{_MODIFIERS}{escaped}\s*=\s*(?:async\s*)?function\b"
        # interface and abstract declarations end in `;`: they need a type before the name, or one after the parentheses
        rf"|^\s*{_MODIFIERS}(?!(?:return|throw|await|new|yield|else|case|typeof)\b)[\w<>\[\],?]+\s+{escaped}\s*\([^)]*\)\s*(?:throws [\w., ]+)?;\s*$"
        rf"|^\s*{_MODIFIERS}{escaped}\s*\([^)]*\)\s*:\s*[\w<>\[\],?| ]+;\s*$"
    )
    return any(declaration.match(line) for line in lines)


class _Resolver:
    def __init__(self, evidence: dict, commit: str | None):
        self.modules = ((evidence or {}).get("repository") or {}).get("modules") or []
        self.repo = Path(evidence["repo_path"]) if (evidence or {}).get("repo_path") else None
        self.scanned_at = (evidence or {}).get("scanned_at")
        self.commit = commit
        self._lines: dict[str, list[str] | None] = {}
        self._changed: dict[str, bool] = {}
        self._modified: dict[str, bool] = {}
        if commit is not None:
            self._check_commit(commit)

    # -- commit ------------------------------------------------------------
    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(  # nosec B603 - git_executable() is an absolute path; the arguments are literals plus a validated commit
            [git_executable(), "-C", str(self.repo), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )

    def _check_commit(self, commit: str) -> None:
        if not commit or commit.startswith("-") or any(c.isspace() or c == "\0" for c in commit):
            raise CommitError(f"{commit!r} is not a commit: give a commit id or a ref name")
        if self.repo is None or not self.repo.is_dir():
            raise CommitError("the scan does not record where the repository is, so a commit cannot be checked")
        try:
            known = self._git("rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
        except (OSError, subprocess.SubprocessError) as exc:
            raise CommitError(f"git could not be run: {exc}") from exc
        if known.returncode != 0:
            raise CommitError(f"commit {commit!r} is not in this repository (is it a git checkout, and was it fetched?)")

    def _changed_since_commit(self, path: str) -> bool:
        if path not in self._changed:
            try:
                done = self._git("diff", "--quiet", self.commit, "--", path)
            except (OSError, subprocess.SubprocessError) as exc:
                raise CommitError(f"git could not compare {path} with {self.commit}: {exc}") from exc
            if done.returncode not in (0, 1):  # 1 means the file differs; anything else is git failing
                raise CommitError(f"git could not compare {path} with {self.commit}: {(done.stderr or '').strip()[:200]}")
            self._changed[path] = done.returncode == 1
        return self._changed[path]

    # -- files -------------------------------------------------------------
    def _file_lines(self, path: str) -> list[str] | None:
        if self.repo is None:
            return None
        if path not in self._lines:
            try:
                self._lines[path] = (self.repo / path).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                self._lines[path] = None
        return self._lines[path]

    def _modified_after_scan(self, path: str) -> bool:
        if self.repo is None or not self.scanned_at:
            return False
        if path not in self._modified:
            self._modified[path] = bool(_files_changed_since_scan(self.repo, [path], self.scanned_at))
        return self._modified[path]

    # -- matching ----------------------------------------------------------
    def resolve(self, frame: dict) -> dict:
        frame_path = (frame.get("file") or "").replace("\\", "/")
        # a deterministic .NET build prints `/_/` for the repository's root, whoever's repository it is
        dotnet_root = frame_path.startswith("/_/") and frame_path.lower().endswith((".cs", ".fs", ".vb"))
        at_root = [m for m in self.modules if m.get("path") == frame_path[3:]] if dotnet_root else []
        if not frame.get("in_app", True) and not at_root:
            return _unavailable(frame)
        jvm_path = _jvm_class_path(frame)
        if jvm_path:
            frame_path = jvm_path
        matches = at_root or [m for m in self.modules if _same_file(frame_path, m.get("path") or "")]
        if not matches:
            return _unavailable(frame)

        best = max(_shared_suffix(frame_path, m["path"]) for m in matches)
        top = [m for m in matches if _shared_suffix(frame_path, m["path"]) == best]
        line = frame.get("line")
        if len(top) > 1:
            return normalize_resolution(
                kind="symbol", line=line, confidence="weak",
                suggestion="ambiguous: " + ", ".join(sorted(m["path"] for m in top)),
            )
        return self._resolve_in(top[0], frame, line)

    def _resolve_in(self, module: dict, frame: dict, line) -> dict:
        path = module["path"]
        symbols = _symbols_of(module)
        notes: list[str] = []
        capped = False  # something says the code may have changed since the trace
        verified = False

        # 1. the source line the trace printed (Python), against the file
        source = (frame.get("source") or "").strip()
        lines = self._file_lines(path) if source and isinstance(line, int) else None
        if lines is not None:
            norm = lambda text: re.sub(r"\s+", " ", text.strip())
            at_line = norm(lines[line - 1]) if 0 < line <= len(lines) else None
            if at_line == norm(source):
                verified = True
            else:
                found = [i + 1 for i, text in enumerate(lines) if norm(text) == norm(source)]
                if len(found) == 1:
                    notes.append(f"the trace's source line is now at line {found[0]}, not line {line}: the code changed since the trace")
                    line, capped = found[0], True
                else:
                    return normalize_resolution(
                        kind="symbol", file=path, line=line, confidence="weak",
                        suggestion=f"line {line} differs from the source line the trace printed: the code changed since the trace",
                    )

        symbol = _innermost(line, symbols, "function") if isinstance(line, int) else None

        # 2. the function name the trace printed, against the function now at that line
        name = _checked_name(frame)
        if name and not verified and (symbol is None or _source_name(symbol.name, frame) != name):
            same_name = [s for s in symbols if s.kind == "function" and _source_name(s.name, frame) == name]
            now_in = f"line {line} is now in {symbol.name}" if symbol else f"line {line} is in no function now"
            if len(same_name) == 1:
                moved = same_name[0]
                return normalize_resolution(
                    kind="symbol", file=path, line=moved.start, end_line=moved.end, symbol=moved.name, confidence="inferred",
                    suggestion=f"the trace was in {name}, but {now_in}; {name} is at lines {moved.start}-{moved.end}: the code changed since the trace",
                )
            strict = (frame.get("file") or "").lower().endswith(_STRICT_NAME_EXTENSIONS) and not frame.get("name_uncertain")
            if strict and not (symbol is None and _innermost(line, symbols, "class") is not None):
                return normalize_resolution(
                    kind="symbol", file=path, line=line, confidence="weak",
                    suggestion=f"the trace names {name}, but {now_in} and {name} {'is declared more than once' if same_name else 'is not in this file'}: the code changed since the trace",
                )

        moved_from = _csharp_moved_from(frame, _source_name(symbol.name, frame)) if symbol and name is None else None
        if moved_from:
            return normalize_resolution(
                kind="symbol", file=path, line=line, confidence="weak",
                suggestion=f"the trace names {moved_from}, but line {line} is now in {symbol.name}: the code changed since the trace",
            )

        if name and verified and (symbol is None or symbol.name != name):
            # The source line is unchanged, so this is probably the same code under a new name (or a nested function the
            # scan does not list). Say so rather than present the new name as what the trace named.
            now = symbol.name if symbol else "no function the scan lists"
            notes.append(f"the trace named {name}, but line {line} is now in {now}: renamed, or a nested function the scan does not list")
            capped = True

        # 3. the file changed after the scan, or since the commit the caller named
        if self.commit is not None and self._changed_since_commit(path):
            notes.append(f"{path} changed since {self.commit[:12]}")
            capped = True
        if self._modified_after_scan(path):
            notes.append("the file was modified after the scan; rescan for exact lines")
            capped = True

        suggestion = "; ".join(notes) or None
        if symbol is None:
            method = _method_name(frame.get("function"))
            in_class = _innermost(line, symbols, "class") if isinstance(line, int) else None
            # A Rust struct, enum or trait does not hold its methods: those are in `impl` blocks.
            if method and in_class and not path.endswith(".rs") and not _is_compiler_name(frame, method):
                # The scanner records the class but not this language's methods: the name comes from the trace,
                # so it must still be there. A renamed or removed method is the code having changed.
                body = self._file_lines(path)
                if body is not None and not _defines(method, body[in_class.start - 1:in_class.end]):
                    return normalize_resolution(
                        kind="symbol", file=path, line=line, confidence="weak",
                        suggestion=f"the trace names {method}, but {path} has no {method} in {in_class.name} now: the code changed since the trace",
                    )
                return normalize_resolution(
                    kind="symbol", file=path, line=line, end_line=in_class.end, symbol=method,
                    confidence="inferred", suggestion=suggestion,
                )
            return normalize_resolution(kind="symbol", file=path, line=line, confidence="inferred", suggestion=suggestion)
        return normalize_resolution(
            kind="symbol", file=path, line=line, end_line=symbol.end, symbol=symbol.name,
            confidence="inferred" if capped else "exact", suggestion=suggestion,
        )


def resolve_frames(evidence: dict, frames: list[dict], *, commit: str | None = None) -> list[dict]:
    """One resolution per frame, in order. Never raises on missing evidence; raises CommitError for an unusable commit."""
    resolver = _Resolver(evidence, commit)
    return [resolver.resolve(frame) for frame in frames]


def resolve_runtime_error(evidence: dict, text: str, *, commit: str | None = None) -> dict | None:
    """Parse a pasted stack trace and resolve each frame; None when it holds no frame.

    `commit` is the commit the trace's code was built from, when known: files that differ from it are downgraded.
    """
    from aletheore.runtime_trace import parse_stack_trace

    parsed = parse_stack_trace(text)
    if parsed is None:
        return None
    resolver = _Resolver(evidence, commit)

    def with_resolutions(frames: list[dict]) -> list[dict]:
        return [{"frame": f, "resolution": resolver.resolve(f)} for f in frames]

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
