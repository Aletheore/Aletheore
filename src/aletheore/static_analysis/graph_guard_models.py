"""Validation predicates the guard-fact engine recognises, per language.

A predicate is a call (or operator) whose truth tells us something about one value:
``x.isdigit()`` is true only for digit strings, so a branch that requires it (or an early
exit that rejects its negation) leaves ``x`` safe for every sink class. Each entry says
which argument carries the checked value, what kind of guarantee the predicate gives, and
how much to trust it:

* ``strong``  – the predicate alone proves the guarantee.
* ``weak``    – the predicate usually helps but does not prove it (an unanchored regex,
                a bare ``startswith`` containment test); a flow guarded only by weak
                checks stays *unknown*, never *proven*.

Kinds map to the sink classes they protect (``PROTECTS``).
"""

from __future__ import annotations

import re

SINK_CLASSES = frozenset({"sql", "command", "path", "html", "ssrf", "redirect", "ldap", "cors_origin", "generic"})
_KNOWN_SINK_CLASSES = SINK_CLASSES - {"generic"}
_NON_SSRF_SINK_CLASSES = _KNOWN_SINK_CLASSES - {"ssrf"}

# kind -> sink classes the guarantee covers
PROTECTS: dict[str, frozenset[str]] = {
    "numeric": _NON_SSRF_SINK_CLASSES,  # digits are not an SSRF host allowlist
    "charset": _NON_SSRF_SINK_CLASSES,  # safe syntax still includes localhost and numeric hosts
    "allowlist": _KNOWN_SINK_CLASSES,    # one of a fixed set of constants
    "local-url": frozenset({"redirect"}),  # ASP.NET local URL validation
    "path-containment": frozenset({"path"}),
    "regex": frozenset(),           # protects nothing until it proves a safe charset
}

# value spec: "recv" (the receiver), "argN" (positional argument N)
# (name, kind, value spec, assurance, receivers or None)
_PY = [
    ("isdigit", "numeric", "recv", "strong", None),
    ("isdecimal", "numeric", "recv", "strong", None),
    ("isnumeric", "numeric", "recv", "strong", None),
    ("isalnum", "charset", "recv", "strong", None),
    # This predicate is lexical and only compares against the supplied root.
    # Without proving both the checked path was canonicalized and the root is
    # trusted, the guard fact alone cannot establish filesystem containment.
    ("is_relative_to", "path-containment", "recv", "weak", None),
    ("fullmatch", "regex", "arg1", "strong", {"re"}),
    ("match", "regex", "arg1", "weak", {"re"}),
    ("search", "regex", "arg1", "weak", {"re"}),
]
_JS = [
    ("isInteger", "numeric", "arg0", "strong", {"Number", "_", "lodash"}),
    ("isSafeInteger", "numeric", "arg0", "strong", {"Number"}),
    # Only global isNaN has a useful false-branch numeric guarantee. Number.isNaN
    # returns false for every non-NaN string too, so it cannot validate input.
    ("isNaN", "numeric", "arg0", "strong", {None, "window", "globalThis"}),
    ("isInt", "numeric", "arg0", "strong", {"validator"}),
    ("isNumeric", "numeric", "arg0", "strong", {"validator"}),
    ("isAlphanumeric", "charset", "arg0", "strong", {"validator"}),
    ("isUUID", "charset", "arg0", "strong", {"validator"}),
    ("test", "regex", "arg0", "strong", None),
    ("isRelative", "path-containment", "arg0", "weak", None),
]
_JAVA = [
    ("isNumeric", "numeric", "arg0", "strong", {"StringUtils", "NumberUtils"}),
    ("isDigits", "numeric", "arg0", "strong", {"NumberUtils", "StringUtils"}),
    ("isParsable", "numeric", "arg0", "strong", {"NumberUtils"}),
    ("isAlphanumeric", "charset", "arg0", "strong", {"StringUtils"}),
    ("matches", "regex", "recv", "strong", None),  # String.matches is a full match
    ("matches", "regex", "arg1", "strong", {"Pattern"}),
    ("startsWith", "path-containment", "recv", "weak", None),
]
_CS = [
    ("TryParse", "numeric", "arg0", "strong", {"int", "Int32", "long", "Int64", "decimal", "Decimal", "double", "Double", "uint", "UInt32"}),
    # ASP.NET's IUrlHelper rejects absolute and protocol-relative redirect URLs.
    ("IsLocalUrl", "local-url", "arg0", "strong", {"Url", "url"}),
    ("IsMatch", "regex", "arg0", "weak", None),
    ("StartsWith", "path-containment", "recv", "weak", None),
]
_GO = [
    ("MatchString", "regex", "arg1", "strong", {"regexp"}),
    ("HasPrefix", "path-containment", "arg0", "weak", {"strings"}),
    ("Contains", "allowlist", "arg1", "strong", {"slices"}),
]
_PHP = [
    ("ctype_digit", "numeric", "arg0", "strong", None),
    ("ctype_alnum", "charset", "arg0", "strong", None),
    ("is_numeric", "numeric", "arg0", "strong", None),
    ("in_array", "allowlist", "arg0", "strong", None),
    ("preg_match", "regex", "arg1", "weak", None),
    ("str_starts_with", "path-containment", "arg0", "weak", None),
]
_RB = [
    ("match?", "regex", "recv", "weak", None),
    ("include?", "allowlist", "arg0", "strong", None),
    ("start_with?", "path-containment", "recv", "weak", None),
    ("Integer", "numeric", "arg0", "strong", None),
]
_RS = [
    ("is_ascii_digit", "numeric", "recv", "strong", None),
    ("is_match", "regex", "arg0", "weak", None),
    ("contains", "allowlist", "arg0", "strong", None),
    ("starts_with", "path-containment", "arg0", "weak", None),
]
_KT = [
    ("isDigitsOnly", "numeric", "recv", "strong", None),
    ("toIntOrNull", "numeric", "recv", "strong", None),
    ("toLongOrNull", "numeric", "recv", "strong", None),
    ("matches", "regex", "arg0", "strong", None),
    ("contains", "allowlist", "arg0", "strong", None),
    ("startsWith", "path-containment", "recv", "weak", None),
]
_SW = [
    ("contains", "allowlist", "arg0", "strong", None),
    ("hasPrefix", "path-containment", "arg0", "weak", None),
    ("Int", "numeric", "arg0", "strong", None),
    ("range", "regex", "recv", "strong", None),
]
_C = [
    ("isdigit", "numeric", "arg0", "weak", None),
    ("regex_match", "regex", "arg0", "strong", {"std", None}),
    ("regex_search", "regex", "arg0", "strong", {"std", None}),
    ("strncmp", "path-containment", "arg0", "weak", None),
]

PREDICATES: dict[str, list] = {
    "python": _PY, "javascript": _JS, "java": _JAVA, "csharp": _CS, "go": _GO, "php": _PHP,
    "ruby": _RB, "rust": _RS, "kotlin": _KT, "swift": _SW, "c_cpp": _C,
}

# Calls that end the current path (their normal return never happens).
EXIT_CALLS: dict[str, frozenset[str]] = {
    "python": frozenset({"exit", "sys.exit", "os._exit", "os.abort", "quit"}),
    # Sending a response or invoking middleware does not stop this JavaScript
    # function from executing its following statements. `return` is modeled by
    # the language control-flow visitor instead.
    "javascript": frozenset({"process.exit"}),
    "java": frozenset({"System.exit"}),
    "csharp": frozenset({"Environment.Exit"}),
    "go": frozenset({"os.Exit", "panic", "log.Fatal", "log.Fatalf", "log.Panic"}),
    "php": frozenset({"exit", "die"}),
    "ruby": frozenset({"exit", "abort", "raise", "fail"}),
    "rust": frozenset({"panic", "unreachable", "std::process::exit", "process::exit"}),
    "kotlin": frozenset({"exitProcess", "error", "TODO"}),
    "swift": frozenset({"fatalError", "exit", "preconditionFailure"}),
    "c_cpp": frozenset({"exit", "abort", "_exit", "quick_exit"}),
}

# Anchored pattern bodies made only of these tokens accept a safe alphabet.
_START = ("^", "\\A")
_STRICT_LOWER_Z = {"csharp", "go", "java", "kotlin", "php", "ruby", "rust", "swift"}
_STRICT_UPPER_Z = {"python"}
_DOLLAR_RELAXED = {"csharp", "java", "kotlin", "php", "python", "ruby", "swift"}
# These engines let `$` match before a final line terminator even without
# multiline mode. JavaScript and Go keep it as a strict end-of-input anchor.


def regex_guarantee(pattern: str, language: str, full_match: bool) -> str | None:
    """``numeric``/``charset`` when ``pattern`` provably accepts only a safe alphabet, else ``None``.

    ``full_match`` is true for APIs that already require the whole string to match
    (``fullmatch``, Java ``matches``); otherwise the pattern must be anchored on both sides.
    """
    body = pattern
    if not full_match:
        if not body.startswith(_START):
            return None
        body = body[2:] if body.startswith("\\A") else body[1:]
        if body.endswith("\\z") and language in _STRICT_LOWER_Z:
            body = body[:-2]
        elif body.endswith("\\Z") and language in _STRICT_UPPER_Z:
            body = body[:-2]
        elif body.endswith("$") and language not in _DOLLAR_RELAXED:
            body = body[:-1]
        else:
            return None
    else:
        body = body.removeprefix("\\A").removeprefix("^")
        if body.endswith("\\z") and language in _STRICT_LOWER_Z:
            body = body[:-2]
        elif body.endswith("\\Z") and language in _STRICT_UPPER_Z:
            body = body[:-2]
        if body.endswith("$") and not body.endswith("\\$"):
            body = body[:-1]
    if not body:
        return None
    tokens = _regex_tokens(body)
    if tokens is None:
        return None
    quantified: list[str] = []
    index = 0
    parts = list(tokens)
    while index < len(parts):
        token = parts[index]
        if token in {"+", "*", "?"} or re.fullmatch(r"\{\d+(?:,\d*)?\}", token):
            index += 1
            continue
        quantified.append(token)
        index += 1
    # reject alternation, groups, wildcards, and negated classes
    if any(token in {".", "|", "(", ")"} or token.startswith("[^") for token in quantified):
        return None
    digits = all(_is_digit_token(token) for token in quantified)
    if digits:
        return "numeric"
    return "charset" if all(_is_safe_token(token) for token in quantified) else None


def _is_digit_token(token: str) -> bool:
    if token in {"\\d", "[0-9]"}:
        return True
    if not token.startswith("[") or not token.endswith("]"):
        return False
    inner = token[1:-1]
    index = 0
    while index < len(inner):
        if inner.startswith("0-9", index):
            index += 3
        elif inner.startswith("\\d", index):
            index += 2
        else:
            return False
    return bool(inner)


def _regex_tokens(pattern: str) -> list[str] | None:
    """Tokenize the small safe-regex subset in one pass, without backtracking."""
    tokens: list[str] = []
    index = 0
    while index < len(pattern):
        start = index
        char = pattern[index]
        if char == "\\":
            if index + 1 >= len(pattern):
                return None
            index += 2
        elif char == "[":
            index += 1
            content_start = index
            while index < len(pattern):
                if pattern[index] == "\\":
                    if index + 1 >= len(pattern):
                        return None
                    index += 2
                elif pattern[index] == "]":
                    break
                else:
                    index += 1
            if index >= len(pattern) or index == content_start:
                return None
            index += 1
        else:
            index += 1
        tokens.append(pattern[start:index])
    return tokens


def _is_safe_token(token: str) -> bool:
    if token in {"\\d", "\\w"}:
        return True
    if token.startswith("["):
        if not token.endswith("]"):
            return False
        inner = token[1:-1]
        if not inner:
            return False
        index = 0
        while index < len(inner):
            char = inner[index]
            if char == "\\":
                if index + 1 >= len(inner) or inner[index + 1] not in {"d", "w"}:
                    return False
                index += 2
            elif char.isascii() and (char.isalnum() or char in "_-"):
                index += 1
            else:
                return False
        return True
    return len(token) == 1 and token.isascii() and (token.isalnum() or token in "_-")
