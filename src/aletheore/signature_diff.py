"""Detects exported function signature changes between two evidence
snapshots (a PR's base and head scans), and cross-references the
dependency graph's own imported_by data to find files that import the
changed function's module but weren't touched in the same PR - the
"you changed this signature, but N dependents weren't updated" gap
Regression Fencing closes.

Deliberately file/import-level, not a full call graph: a file being
flagged here means it imports the module containing the changed
function, not necessarily that it calls that specific function - no
call-graph/reference tracking exists (or is planned) at that
granularity. This matches what the dependency graph actually tracks
today and is a genuine, real signal even at that coarser level.
"""

from typing import NamedTuple


_JS_REGEX_PREFIX_KEYWORDS = frozenset(
    {"return", "typeof", "yield", "await", "throw", "case", "delete", "void", "in", "of", "else", "new"}
)
_SWIFT_REGEX_PREFIX_KEYWORDS = frozenset({"return", "throw", "try", "await", "case", "in", "else"})
_RUBY_REGEX_PREFIX_KEYWORDS = frozenset({"return", "yield", "case", "in", "else", "then", "when", "and", "or", "not"})


class _Syntax(NamedTuple):
    """What `/` and `<` can mean in a language. The default allows both, for a caller that does not know the file."""

    regex_literals: bool = True
    angle_generics: bool = True
    regex_prefix_keywords: frozenset[str] = _JS_REGEX_PREFIX_KEYWORDS
    positional_only_slash: bool = True


def _index_functions(evidence: dict) -> dict[tuple[str, str], str | None]:
    """(file_path, function_name) -> params string, across the whole repo."""
    index: dict[tuple[str, str], str | None] = {}
    repository = evidence.get("repository") if isinstance(evidence, dict) else None
    modules = repository.get("modules") if isinstance(repository, dict) else None
    for module in modules if isinstance(modules, list) else ():
        if not isinstance(module, dict):
            continue
        path = module.get("path")
        symbols = module.get("symbols")
        functions = symbols.get("functions") if isinstance(symbols, dict) else None
        for fn in functions if isinstance(functions, list) else ():
            if isinstance(fn, dict) and isinstance(fn.get("name"), str):
                index[(path, fn["name"])] = fn.get("params")
    return index


_TWO_CHAR_TOKENS = ("=>", "<=", ">=", "==", "!=", "<<", ">>", "++", "--", "->", "//")
_OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}"}
_CLOSE_TO_OPEN = {")": "(", "]": "[", "}": "{"}
# Elsewhere `/` is only ever division, and `new` or `delete` can be an ordinary name: `b = new / 2, *, c, d = x / 3`.
_REGEX_LITERAL_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte", ".rb", ".swift")
# Here `<` and `>` only ever compare, so `limit=x<y, required: z>w` is two parameters and not one type argument list.
_NO_ANGLE_GENERICS_SUFFIXES = (".py", ".pyi", ".rb", ".php")


def _syntax_for_path(path: str | None) -> _Syntax:
    if not path:
        return _Syntax()
    name = path.lower()
    if name.endswith(".swift"):
        return _Syntax(True, True, _SWIFT_REGEX_PREFIX_KEYWORDS, False)
    if name.endswith(".rb"):
        return _Syntax(True, False, _RUBY_REGEX_PREFIX_KEYWORDS, False)
    if name.endswith(_REGEX_LITERAL_SUFFIXES):
        return _Syntax(True, True, _JS_REGEX_PREFIX_KEYWORDS, False)
    return _Syntax(
        False,
        not name.endswith(_NO_ANGLE_GENERICS_SUFFIXES),
        frozenset(),
        name.endswith((".py", ".pyi")),
    )


def _skip_quoted(text: str, start: int) -> int | None:
    """Return index after matching closing quote, or None if unmatched (e.g. apostrophe in comment)."""
    quote_char = text[start]
    i = start + 1
    n = len(text)
    escaped = False
    while i < n:
        char = text[i]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == quote_char:
            return i + 1
        i += 1
    return None


def _skip_regex(text: str, start: int) -> int | None:
    """Return index after a `/pattern/` literal when `/` starts a regex, or None."""
    n = len(text)
    if start + 1 >= n or text[start + 1] in "/*":
        return None
    i = start + 1
    in_class = False
    escaped = False
    while i < n:
        char = text[i]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "[" and not in_class:
            in_class = True
        elif char == "]" and in_class:
            in_class = False
        elif char == "/" and not in_class:
            return i + 1
        i += 1
    return None


def _scan_trivia_or_literal(
    text: str, i: int, allow_regex: bool, after_param_sep: bool, allow_pos_only: bool
) -> tuple[int, bool, bool] | None:
    """Skip whitespace, block comments, closed quotes, and regex literals. Returns (next_idx, allow_regex, after_sep)."""
    n = len(text)
    if text[i].isspace():
        j = i + 1
        while j < n and text[j].isspace():
            j += 1
        return j, allow_regex, after_param_sep
    if text.startswith("/*", i):
        end = text.find("*/", i + 2)
        if end != -1:
            return end + 2, allow_regex, after_param_sep
    if text[i] in "\"'`":
        end = _skip_quoted(text, i)
        if end is not None:
            return end, False, False
        return None
    is_pos_only_slash = after_param_sep and allow_pos_only and text[i + 1 :].lstrip()[:1] in ("", ",", ")")
    if text[i] == "/" and allow_regex and not is_pos_only_slash:
        end = _skip_regex(text, i)
        if end is not None:
            return end, False, False
    return None


def _next_allow_regex(tok: str, current_allow: bool, prefix_keywords: frozenset[str]) -> bool:
    if tok in ("++", "--"):
        return False
    if tok == "!":
        return current_allow
    if tok in (")", "]", "}"):
        return False
    if tok[0].isalnum() or tok[0] in "_$":
        return tok in prefix_keywords
    return True


def _paired_angle_brackets(text: str, syntax: _Syntax) -> set[int]:
    """Return indices of paired generic '<' and '>' characters outside strings, regexes, and operators."""
    paired: set[int] = set()
    # Stack entries are (char, index, opened_after_default) for '<', '(', '[', '{'.
    stack: list[tuple[str, int, bool]] = []
    bracket_depth = 0
    in_default = False
    allow_regex = True
    after_param_sep = True
    i = 0
    n = len(text)
    while i < n:
        skipped = _scan_trivia_or_literal(
            text, i, allow_regex and syntax.regex_literals, after_param_sep, syntax.positional_only_slash
        )
        if skipped is not None:
            i, allow_regex, after_param_sep = skipped
            continue
        char = text[i]
        if char == ">" and stack and stack[-1][0] == "<":
            _, open_idx, _ = stack.pop()
            paired.add(open_idx)
            paired.add(i)
            allow_regex = True
            after_param_sep = False
            i += 1
            continue
        matched_two = next((tok for tok in _TWO_CHAR_TOKENS if text.startswith(tok, i)), None)
        if matched_two is not None:
            allow_regex = _next_allow_regex(matched_two, allow_regex, syntax.regex_prefix_keywords)
            after_param_sep = False
            i += len(matched_two)
            continue
        if char.isalnum() or char in "_$":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            allow_regex = _next_allow_regex(text[i:j], allow_regex, syntax.regex_prefix_keywords)
            after_param_sep = False
            i = j
            continue
        if char == "=" and bracket_depth == 0:
            if in_default:
                # Only discard '<' opened after a parameter default, preserving `<T = X, U = Y>` type params.
                while stack and stack[-1][0] == "<" and stack[-1][2]:
                    stack.pop()
            in_default = True
        elif char == "," and not stack:
            in_default = False
        elif char in _OPEN_TO_CLOSE:
            stack.append((char, i, False))
            bracket_depth += 1
        elif char == "<":
            # Spaced `x < y` inside a default expression is a binary comparison, not a generic type arg list.
            is_spaced_cmp = in_default and i > 0 and text[i - 1].isspace() and i + 1 < n and text[i + 1].isspace()
            if not is_spaced_cmp:
                stack.append((char, i, in_default and bracket_depth == 0))
        elif char in _CLOSE_TO_OPEN:
            expected = _CLOSE_TO_OPEN[char]
            while stack and stack[-1][0] == "<":
                stack.pop()
            if stack and stack[-1][0] == expected:
                stack.pop()
                bracket_depth = max(0, bracket_depth - 1)
        allow_regex = _next_allow_regex(char, allow_regex, syntax.regex_prefix_keywords)
        after_param_sep = char in ("(", ",")
        i += 1
    return paired


def _iter_tokens(text: str, syntax: _Syntax = _Syntax()):
    """Yield `(index, token, at_top_level)` outside literals/comments, handling generics and operators."""
    paired_angles = _paired_angle_brackets(text, syntax) if syntax.angle_generics else set()
    depth = 0
    allow_regex = True
    after_param_sep = True
    i = 0
    n = len(text)
    while i < n:
        skipped = _scan_trivia_or_literal(
            text, i, allow_regex and syntax.regex_literals, after_param_sep, syntax.positional_only_slash
        )
        if skipped is not None:
            i, allow_regex, after_param_sep = skipped
            continue
        char = text[i]
        if char == ">" and i in paired_angles:
            yield i, char, depth == 0
            depth = max(0, depth - 1)
            allow_regex = True
            after_param_sep = False
            i += 1
            continue
        matched_two = next((tok for tok in _TWO_CHAR_TOKENS if text.startswith(tok, i)), None)
        if matched_two is not None:
            yield i, matched_two, depth == 0
            allow_regex = _next_allow_regex(matched_two, allow_regex, syntax.regex_prefix_keywords)
            after_param_sep = False
            i += len(matched_two)
            continue
        if char.isalnum() or char in "_$":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            allow_regex = _next_allow_regex(text[i:j], allow_regex, syntax.regex_prefix_keywords)
            after_param_sep = False
            i = j
            continue
        yield i, char, depth == 0
        if char in "([{" or (char == "<" and i in paired_angles):
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        allow_regex = _next_allow_regex(char, allow_regex, syntax.regex_prefix_keywords)
        after_param_sep = char in ("(", ",")
        i += 1


def _split_params(params: str, syntax: _Syntax = _Syntax()) -> list[str]:
    """Top-level comma-separated parameters from a raw parameter list.

    Splits only at depth zero so a default value or generic type
    containing commas - `Callable[[str], int | None] | None = None`,
    `dict[str, int]`, `foo=(1, 2)` - stays a single parameter. Also
    tracks whether we're inside a quoted string literal: a bracket
    character or comma inside one (`sep: str = ", "`) is text, not
    structure, and must not affect depth or trigger a split. Real bug
    found via audit: without this, a purely additive parameter whose
    default is a string containing a comma got torn into two bogus
    "parameters", which made is_backward_compatible_change reject it -
    exactly the false-positive-noise-on-a-merge-blocking-check failure
    this module exists to prevent (see its own module docstring).
    """
    inner = params.strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    parts: list[str] = []
    start = 0
    for idx, tok, top_level in _iter_tokens(inner, syntax):
        if tok == "," and top_level:
            part = inner[start:idx].strip()
            if part:
                parts.append(part)
            start = idx + 1
    tail = inner[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _is_optional_param(param: str, syntax: _Syntax = _Syntax()) -> bool:
    """Whether an added parameter leaves existing callers working.

    A default value (`x=1`, `int x = 5`, `$x = 5`), a TypeScript optional
    (`x?: number`), and Python's keyword-only/positional-only markers
    (`*`, `/`) all add nothing a caller must pass. Variadics (`*args`,
    `**kwargs`, `...rest`) likewise. Languages without defaults - Go, Java,
    Rust - simply never match here, so additions there stay flagged, which
    is correct: they really do break callers.
    """
    if param in {"*", "/"}:
        return True
    if param.startswith(("*", "...")):
        return True
    if any(tok == "=" and top_level for _idx, tok, top_level in _iter_tokens(param, syntax)):
        return True
    name = param.split(":", 1)[0].strip()
    return name.endswith("?")


def is_backward_compatible_change(old_params: str | None, new_params: str | None, path: str | None = None) -> bool:
    """True when the new signature only appends parameters that callers can
    keep omitting.

    Found by dogfooding: the first real PR this feature ran on flagged a
    function that had gained a keyword-only `context: str = "output"`
    argument. No caller could possibly break, yet the check posted a
    merge-blocking-eligible Check Run naming a file that merely imports the
    module. Flagging additive, backward-compatible changes is noise, and
    noise on a check people are told to require in branch protection is
    worse than no check.
    """
    if old_params is None or new_params is None:
        return False
    syntax = _syntax_for_path(path)
    old_parts = _split_params(old_params, syntax)
    new_parts = _split_params(new_params, syntax)
    if len(new_parts) < len(old_parts):
        return False
    # Everything the old signature had must still be there, unchanged and in
    # order - a rename or reorder can break callers even with the same count.
    if new_parts[: len(old_parts)] != old_parts:
        return False
    return all(_is_optional_param(p, syntax) for p in new_parts[len(old_parts) :])


def find_changed_signatures(old_evidence: dict, new_evidence: dict) -> list[dict]:
    """Functions present in both snapshots whose params text differs.

    A function that's new or removed entirely isn't a "signature change" -
    that's a different, already-visible kind of edit (it shows up in the
    diff comment's added/removed symbols, not here). Only an existing
    function whose parameter list changed counts.

    Purely additive changes that keep every existing caller working are
    excluded too - see is_backward_compatible_change. A caller that cannot
    break is not a caller that needs updating.
    """
    old_index = _index_functions(old_evidence)
    new_index = _index_functions(new_evidence)
    changed = []
    for (path, name), new_params in new_index.items():
        old_params = old_index.get((path, name))
        if (path, name) not in old_index or new_params is None or old_params == new_params:
            continue
        if is_backward_compatible_change(old_params, new_params, path):
            continue
        changed.append(
            {"file": path, "function": name, "old_params": old_params, "new_params": new_params}
        )
    return changed


def find_regression_fence_violations(
    old_evidence: dict, new_evidence: dict, changed_files: list[str]
) -> list[dict]:
    """Each changed_signatures entry, enriched with the subset of its
    module's imported_by files that weren't touched in this PR. Only
    signature changes with at least one such untouched dependent are
    returned - a change where every importer was already updated in the
    same PR isn't a violation."""
    changed_files_set = set(changed_files)
    changed_signatures = find_changed_signatures(old_evidence, new_evidence)
    if not changed_signatures:
        return []

    module_imported_by = {
        module.get("path"): module.get("imported_by") or []
        for module in new_evidence.get("repository", {}).get("modules", [])
    }

    violations = []
    for change in changed_signatures:
        importers = module_imported_by.get(change["file"], [])
        untouched = sorted(f for f in importers if f not in changed_files_set)
        if untouched:
            violations.append({**change, "untouched_callers": untouched})
    return violations
