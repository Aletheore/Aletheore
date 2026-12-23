"""Keep credentials out of the stored facts and out of everything rendered from source.

A fact quotes source: a default, an argument, a condition, a short body. Where that source holds a hard-coded credential,
the fact would copy it into graph.db and into answers handed to an agent, so the value is replaced and its name and line
are kept. "What secret does the config use" is then answered with where it is set, not what it is.

A string is taken for a credential when the thing it is assigned to is named like one (`db_password`, `jwt.secret`,
`API_TOKEN`), or when it matches one of the token shapes the secrets check knows."""
from __future__ import annotations

import re
from dataclasses import fields, is_dataclass, replace
from functools import lru_cache
from operator import is_

from aletheore.secrets import SECRET_PATTERNS

from .model import Call, FieldFacts, FileFacts, Setting

REDACTED = "[redacted]"

_WORD = (r"(?:password|passwd|passphrase|pwd|secret|token|credentials?"
         r"|(?:api|secret|access|private|signing|encryption|auth|client|jwt|master|service)[_-]?key)")
_QUOTED = r"""(?P<q>["'`])(?P<val>(?:\\.|(?!(?P=q))[^\\])+)(?P=q)"""
# What may stand between a credential's name and its value: `= "x"`, `: "x"`, `"]= "x"`, `: str = "x"`, `[] = "x"`,
# `== "x"`, `|| "x"`, `("DB_PASSWORD", "x")` and the setter form `setPassword("x")`.
_NAMED = re.compile(
    rf"""(?ix) (?:
        {_WORD} (?![a-z0-9_-]) ["'`]? \]? (?:\[\w*\])? \s*
            (?: (?::\s*[\w.\[\]<>?|&]{{1,40}}\s*)? (?:=>|[=!]==?|:=|=) | : | \|\| | \?\? | \?: | \bor\b ) \s* [bfru&]{{0,2}}
      | (?:env|environ\.get|fetch) \( \s* ["'][\w.-]{{0,60}}?{_WORD}["'] \s* , \s*
      | \b(?:set|with)_?\w{{0,20}}?{_WORD} \( \s*
    ) {_QUOTED}""",
)
# A credential written as a bare number (`password: 12345678`). Six digits or more: shorter numbers
# after such a name are limits and counts (`max_token = 4096`).
_NAMED_NUMBER = re.compile(rf"""(?ix) ( {_WORD} (?![a-z0-9_-]) ["'`]? \]? \s* (?::\s*\w{{1,40}}\s*)? (?:=>|[=!]==?|:=|=|:) \s* ) \d{{6,}} (?![\w.])""")
# `#define DB_PASSWORD 12345678` and `#define API_TOKEN "x"` in quoted source: no operator stands between name and value.
_DEFINED = re.compile(rf"""(?i)(?P<head>\#[ \t]*define[ \t]+(?P<name>\w{{0,60}}?{_WORD})[ \t]+\(?)(?P<value>\d{{6,}}\w*|"(?:\\.|[^"\\\n])+")""")
_NUMBER_VALUE = re.compile(r"\d{6,}")
_NAME = re.compile(rf"(?i){_WORD}$")
_QUOTED_VALUE = re.compile(rf"(?s)[bfru&]{{0,2}}{_QUOTED}")
# Every name `_WORD` accepts holds one of these, and testing for them is ten times faster than matching it.
_STEMS = ("passw", "passphrase", "pwd", "secret", "token", "cred", "key", "bearer", "://")
# The shortest token shape the secrets check knows is 15 characters, none of them a space.
_TOKEN_RUN = re.compile(r"\S{15,}")
_URL_PASSWORD = re.compile(r"(://[^\s:/@\"']{0,80}:)([^\s@/\"'${<%][^\s@/\"']{0,200})(?=@)")
_BEARER = re.compile(r"(?i)(\bbearer\s+)([a-z0-9._~+/-]{16,}=*)")
_SHAPES = [(p, g) for name, p, g in SECRET_PATTERNS if name != "generic_credential_assignment"]
# The whole key, not only the header the secrets check looks for; it may be split over joined string literals.
_PRIVATE_KEY = re.compile(r"""-----BEGIN [A-Z ]{0,40}PRIVATE KEY(?: BLOCK)?-----(?:[A-Za-z0-9+/=\s\\.:,-]|["'][\s+.\\]*["'])*""")
# Too short for a token, and with nothing in it that could stand between a name and a value.
_HARMLESS = re.compile(r"""[\w\s.,'"`$>\[\]!+/*@%&;-]{0,15}""")
_ANY_SHAPE = re.compile("|".join(f"(?:{p.pattern})" for p, _g in _SHAPES))
_SETTER = re.compile(rf"(?i)\b(?:set|with)_?\w{{0,20}}?{_WORD}$")
# What is handed to something that holds credentials: `new BasicAWSCredentials("id", "key")`, `creds::StaticProvider p("id", "key")`.
# A lookup (`get_credentials("billing-db")`, `credentials.get("name")`) is handed a name, not a credential.
_HOLDER_NAME = r"[\w.:]{0,80}?(?:creds|credentials?)[\w.:]{0,60}"
_HOLDER = re.compile(rf"(?i){_HOLDER_NAME}")
_HOLDER_CALL = re.compile(rf"(?i)(?<![\w.:])(?P<callee>{_HOLDER_NAME})(?P<open>(?:\s+\w{{1,60}})?\s*[({{]\s*)(?P<args>[bfru&]{{0,2}}[\"'`][^(){{}}]{{0,2000}})")
_MAKER = re.compile(r"(?i)new|static|basic|\w*provider$")        # `creds::StaticProvider`, but not `Credentials::ParseXML`
_LOOKUP = re.compile(r"(?i)(?:^|[.:_])(?:to|get|load|find|fetch|read|list|delete|remove|has|check|validate|verify|log|print|is|from)(?![a-z])|(?:^|[.:])(?:to|get|load|find|fetch|read|list|delete|remove|has|check|validate|verify|is|from)[A-Z]")
# `INVALID_TOKEN = "Token has expired"` and `RESET_PASSWORD = "/auth/reset"` name a message or a route, not a credential.
_ABOUT = re.compile(r"(?i)invalid|incorrect|wrong|missing|expired|bad|error|err_|msg|message|forgot|reset|require|change|no_")
_REFERENCE = re.compile(r"\$?\{[^}]*\}|<[^>]*>|%\(?\w*\)?s|\[redacted\]")
_LEXER = re.compile(r"(?i)^token(?:\[\w*\])?\s*[=!]==?\s*$")
_TRAILING_NAME = re.compile(r"[\w.-]{0,60}$")


def _is_plain(name: str, value: str) -> bool:
    """Whether `value` is visibly not a credential although `name` reads like one."""
    if _REFERENCE.fullmatch(value) or not re.search(r"[^\W_]", value) or re.match(r"--?[a-z]", value):
        return True             # `${DB_PASSWORD}`; a parser's `token == "("` or `token == "--port"`
    if value in ("include", "omit", "same-origin"):
        return True             # the browser's `credentials` modes
    if value.count(" ") >= 4 and value[0].isupper():
        return True             # a sentence: `api_token: "Optional API token; by default ..."`
    letters = re.sub(r"[^a-z]", "", value.lower())
    if len(letters) >= 4 and value.isidentifier() and re.sub(r"[^a-z]", "", name.lower()).endswith(letters):
        return True             # a field name such as `PASSWORD = "password"`
    return bool(_ABOUT.search(name)) and (" " in value or re.fullmatch(r"[a-z/][a-z_./{}:-]*", value) is not None)


def _named(match: re.Match) -> str:
    before = _TRAILING_NAME.search(match.string[max(0, match.start() - 60):match.start()]).group()
    head = match.string[match.start():match.start("q")]
    value = match.group("val")
    if _is_plain(before + head, value):
        return match.group()
    if _LEXER.search(head) and not before.strip(" ([.") and not re.search(r"\d", value):
        return match.group()    # `token == "fragment"`, `token[0] == "schema"`: a word being parsed
    if match.group("q") == "`" and head.rstrip().endswith(":"):
        return match.group()    # prose in a comment: "the secret: `claim_key` is checked"
    return f"{head}{match.group('q')}{REDACTED}{match.group('q')}"


def _defined(match: re.Match) -> str:
    value = match.group("value")
    if not value.startswith('"'):
        return match.group("head") + REDACTED
    return match.group() if _is_plain(match.group("name"), value[1:-1]) else f'{match.group("head")}"{REDACTED}"'


def _holds_credentials(callee: str) -> bool:
    callee = callee.removeprefix("new ")
    if _SETTER.search(callee) is not None:
        return True
    if _HOLDER.fullmatch(callee) is None or _LOOKUP.search(callee) is not None:
        return False
    last = re.split(r"[.:]+", callee)[-1]
    return _HOLDER.fullmatch(last) is not None or _MAKER.match(last) is not None


def _hide_quoted(text: str) -> str:
    return _QUOTED_VALUE.sub(lambda m: f"{m.group('q')}{REDACTED}{m.group('q')}", text)


@lru_cache(maxsize=16384)          # names and short texts repeat all through a file
def redact_text(text: str) -> str:
    """`text` with each credential value in it replaced."""
    if _HARMLESS.fullmatch(text) and " or " not in text:
        return text             # most of what a fact holds
    if "PRIVATE KEY" in text:
        text = _PRIVATE_KEY.sub(REDACTED, text)
    low = text.lower()
    if any(stem in low for stem in _STEMS):
        text = _HOLDER_CALL.sub(lambda m: m.group("callee") + m.group("open") + _hide_quoted(m.group("args")) if _holds_credentials(m.group("callee")) else m.group(), text)
        text = _NAMED.sub(_named, text)
        text = _NAMED_NUMBER.sub(rf"\1{REDACTED}", text)
        text = _DEFINED.sub(_defined, text)
        text = _URL_PASSWORD.sub(rf"\1{REDACTED}", text)
        text = _BEARER.sub(rf"\1{REDACTED}", text)
    runs = " ".join(_TOKEN_RUN.findall(text))
    for pattern, group in _SHAPES if runs and _ANY_SHAPE.search(runs) else ():
        text = pattern.sub(lambda m, g=group: m.group().replace(m.group(g), REDACTED), text)
    return text


def redact_value(name: str, value: str) -> str:
    """The source text of what `name` is set to, with any credential in it replaced."""
    if _NAME.search(name):
        m = _QUOTED_VALUE.match(value.strip())
        if m and not _is_plain(name, m.group("val")):
            return f"{m.group('q')}{REDACTED}{m.group('q')}"
        if _NUMBER_VALUE.fullmatch(value.strip()):
            return REDACTED
    return redact_text(value)


def redact_args(callee: str, args: str) -> str:
    """Call arguments with credentials replaced; every quoted value is one when the callee sets or holds
    a credential (`set_password("x")`, `Credentials("x", "y")`)."""
    return _hide_quoted(args) if _holds_credentials(callee) else redact_text(args)


_FIELD_NAMES: dict[type, tuple[str, ...]] = {}


def _walk(item):
    kind = type(item)
    if kind is str:
        return redact_text(item)
    if kind is tuple:
        new = tuple([_walk(x) for x in item])
        return item if all(map(is_, item, new)) else new
    names = _FIELD_NAMES.get(kind)
    if names is None:
        names = _FIELD_NAMES[kind] = tuple(f.name for f in fields(item)) if is_dataclass(item) else ()
    changes = {}
    for name in names:
        old = getattr(item, name)
        if not old or old is True or type(old) is int:
            continue
        if kind is FieldFacts and name == "default":
            new = redact_value(item.name, old)
        elif kind is Call and name == "args_text":
            new = redact_args(item.callee_text, old)
        elif kind is Setting and name == "value":
            new = redact_value(item.key, old)
        else:
            new = _walk(old)
        if new is not old and new != old:
            changes[name] = new
    return replace(item, **changes) if changes else item


def redact_facts(facts: FileFacts) -> FileFacts:
    """`facts` (or any fact record, or a tuple of them) with credential values replaced; the file path, names and lines are untouched unless they hold one."""
    return _walk(facts)
