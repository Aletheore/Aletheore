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


def _index_functions(evidence: dict) -> dict[tuple[str, str], str | None]:
    """(file_path, function_name) -> params string, across the whole repo."""
    index: dict[tuple[str, str], str | None] = {}
    for module in evidence.get("repository", {}).get("modules", []):
        path = module.get("path")
        for fn in module.get("symbols", {}).get("functions", []):
            index[(path, fn["name"])] = fn.get("params")
    return index


_TWO_CHAR_TOKENS = ("=>", "<=", ">=", "==", "!=", "<<", ">>", "->")
_OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}"}
_CLOSE_TO_OPEN = {")": "(", "]": "[", "}": "{"}
_REGEX_PREV_CHARS = set("([=;:?!&|^~+-*/%<>{")


def _skip_quoted(text: str, start: int) -> int:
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
    return n


def _skip_regex(text: str, start: int, prev_sig: str | None) -> int | None:
    """Return index after a JS/TS/Ruby `/pattern/` literal, or None if `/` is division/marker."""
    n = len(text)
    if start + 1 >= n or text[start + 1] in "/*":
        return None
    if prev_sig is not None and prev_sig not in _REGEX_PREV_CHARS and not (
        prev_sig == "," and text[start + 1 :].lstrip()[:1] not in ("", ",", ")")
    ):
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


def _scan_literal_end(text: str, i: int, prev_sig: str | None) -> int | None:
    if text[i] in "\"'`":
        return _skip_quoted(text, i)
    if text[i] == "/":
        return _skip_regex(text, i, prev_sig)
    return None


def _paired_angle_brackets(text: str) -> set[int]:
    """Return indices of paired generic '<' and '>' characters outside strings, regexes, and operators."""
    paired: set[int] = set()
    # Stack entries are (char, index, opened_after_default) for '<', '(', '[', '{'.
    stack: list[tuple[str, int, bool]] = []
    bracket_depth = 0
    in_default = False
    prev_sig: str | None = None
    i = 0
    n = len(text)
    while i < n:
        lit_end = _scan_literal_end(text, i, prev_sig)
        if lit_end is not None:
            prev_sig = text[lit_end - 1]
            i = lit_end
            continue
        char = text[i]
        if char == ">" and stack and stack[-1][0] == "<":
            _, open_idx, _ = stack.pop()
            paired.add(open_idx)
            paired.add(i)
            prev_sig = char
            i += 1
            continue
        matched_two = next((tok for tok in _TWO_CHAR_TOKENS if text.startswith(tok, i)), None)
        if matched_two is not None:
            prev_sig = matched_two[-1]
            i += len(matched_two)
            continue
        if char == "=" and bracket_depth == 0:
            if in_default:
                # A second bare '=' at top-level bracket depth starts a new param's default; drop any unclosed '<'.
                while stack and stack[-1][0] == "<":
                    stack.pop()
            in_default = True
        elif char == "," and not stack:
            in_default = False
        elif char in _OPEN_TO_CLOSE:
            stack.append((char, i, False))
            bracket_depth += 1
        elif char == "<":
            # Space on both sides (`x < y`) marks a binary comparison rather than a generic argument list.
            is_spaced_cmp = i > 0 and text[i - 1].isspace() and i + 1 < n and text[i + 1].isspace()
            if not is_spaced_cmp:
                stack.append((char, i, in_default and bracket_depth == 0))
        elif char in _CLOSE_TO_OPEN:
            expected = _CLOSE_TO_OPEN[char]
            while stack and stack[-1][0] == "<":
                stack.pop()
            if stack and stack[-1][0] == expected:
                stack.pop()
                bracket_depth = max(0, bracket_depth - 1)
        if not char.isspace():
            prev_sig = char
        i += 1
    return paired


def _iter_tokens(text: str):
    """Yield `(index, token, at_top_level)` outside string/regex literals, handling generics and operators."""
    paired_angles = _paired_angle_brackets(text)
    depth = 0
    prev_sig: str | None = None
    i = 0
    n = len(text)
    while i < n:
        lit_end = _scan_literal_end(text, i, prev_sig)
        if lit_end is not None:
            prev_sig = text[lit_end - 1]
            i = lit_end
            continue
        char = text[i]
        if char == ">" and i in paired_angles:
            yield i, char, depth == 0
            depth = max(0, depth - 1)
            prev_sig = char
            i += 1
            continue
        matched_two = next((tok for tok in _TWO_CHAR_TOKENS if text.startswith(tok, i)), None)
        if matched_two is not None:
            yield i, matched_two, depth == 0
            prev_sig = matched_two[-1]
            i += len(matched_two)
            continue
        yield i, char, depth == 0
        if char in "([{" or (char == "<" and i in paired_angles):
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        if not char.isspace():
            prev_sig = char
        i += 1


def _split_params(params: str) -> list[str]:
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
    for idx, tok, top_level in _iter_tokens(inner):
        if tok == "," and top_level:
            part = inner[start:idx].strip()
            if part:
                parts.append(part)
            start = idx + 1
    tail = inner[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _is_optional_param(param: str) -> bool:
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
    if any(tok == "=" and top_level for _idx, tok, top_level in _iter_tokens(param)):
        return True
    name = param.split(":", 1)[0].strip()
    return name.endswith("?")


def is_backward_compatible_change(old_params: str | None, new_params: str | None) -> bool:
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
    old_parts = _split_params(old_params)
    new_parts = _split_params(new_params)
    if len(new_parts) < len(old_parts):
        return False
    # Everything the old signature had must still be there, unchanged and in
    # order - a rename or reorder can break callers even with the same count.
    if new_parts[: len(old_parts)] != old_parts:
        return False
    return all(_is_optional_param(p) for p in new_parts[len(old_parts) :])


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
        if is_backward_compatible_change(old_params, new_params):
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
