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
         r"|(?:api|secret|access|private|signing|encryption|auth|client|jwt|master|service)[_-]?key"
         r"|(?<![a-z])pass|(?-i:(?<=[a-z])Pass))")
_QUOTED = r"""(?P<q>["'`])(?P<val>(?:\\.|(?!(?P=q))[^\\])+)(?P=q)"""
# What may stand between a credential's name and its value: `= "x"`, `: "x"`, `"]= "x"`, `: str = "x"`, `[] = "x"`,
# `== "x"`, `|| "x"`, `("DB_PASSWORD", "x")` and the setter form `setPassword("x")`.
_NAMED = re.compile(
    rf"""(?ix) (?:
        {_WORD} (?![a-z0-9_-]) ["'`]? \]? (?:\[\w*\])? \s*
            (?: (?::\s*[\w.\[\]<>?|&]{{1,40}}\s*)? (?:=>|[=!]==?|:=|\|\|=|&&=|\?\?=|\+=|=) | : | \|\| | \?\? | \?: | \bor\b ) \s* [bfru&]{{0,2}}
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
_NAME = re.compile(rf"(?i){_WORD}[\"'`\]\s]*$")
# A credential whose quoted text was cut off before it got here: no closing quote follows.
_OPEN_VALUE = re.compile(rf"""(?is)({_WORD}(?![a-z0-9_-])["'`]?\]?\s*(?::\s*\w{{1,40}}\s*)?(?:=>|[=!]==?|:=|=|:)\s*)(["'`])(?:\\.|(?!\2)[^\\])*\Z""")
# `password = <any expression>`: where the expression starts. It is then read piece by piece.
_GIVEN = re.compile(rf"""(?i){_WORD}(?![a-z0-9_-])["'`]?\]?\s*(?::\s*[\w.\[\]<>?&]{{1,40}}\s*)?(?:=>|:=|\|\|=|&&=|\?\?=|\+=|=(?!=)|:(?!:))\s*""")
_LITERAL = re.compile(r"""(["'`])(?:\\.|(?!\1)[^\\])*\1""", re.S)
_USER_AND_PASSWORD = re.compile(r"""(?i)(\bauth["'`]?\s*(?:=>|[=:])\s*[\[(][^()\[\]]{0,80}?,\s*)(["'`])(?:\\.|(?!\2)[^\\])*\2""")
_PIECE = re.compile(r"""(?P<text>[bfru&]{0,2}(?P<q>["'`])(?:\\.|(?!(?P=q))[^\\])*(?P=q))|(?P<word>[\w$]+)|(?P<space>\s+)|(?P<sign>[=!]==?|.)""", re.S)
# An operand may follow these; two operands side by side are two statements.
_JOINS = frozenset("or and not if else in is as when then OR AND".split())
_STARTS = frozenset("new await try return throw".split())
_IS_KEY = re.compile(r"\s*(?:=>|:(?!:))")
_HOLDS_VALUE = frozenset(("value", "default", "raw", "text", "data", "plain", "plaintext", "fallback"))
_RANDOM = re.compile(r"(?s)(?=.*\d)(?=.*[A-Za-z])(?![A-Za-z]+(?:[-_.:/ ][A-Za-z]+)*[-_.:/ ]\d{1,3}\Z)\S{8,}")
# The first thing handed to one of these, or written in `x[...]`, is a name: `os.getenv("DB_PASSWORD")`, `env["DB_PASSWORD"]`.
_NAMES_IT = re.compile(r"(?i)(?:env\w*|\bvar|config\w*|get\w*|fetch\w*|find\w*|lookup\w*|read\w*|load\w*|param\w*|header|query|input)\s*[(\[]\s*$|[\w)\]]\s*\[\s*$")
_ADDRESS = re.compile(r"(?i)[a-z][a-z0-9+.-]*://|[/.]|.*\s", re.S)
_CONVERTS = re.compile(
    r"(?i)(?:\b(?:from(?:_str|string|_utf8)?|bytes?|new string|string|str|secret\w*|to_?string|to_?owned|into|strip|trim|encode\w*|decode\w*|getbytes"
    r"|tochararray|unwrap|some|optional|of|f)|\]byte|(?-i:[A-Z])\w*(?:key|token|password|passphrase|credentials?))\s*$")
_OTHER_STRING = re.compile(r"""<<[~<-]?["']?[A-Za-z_]|%[qQwW]?[(\[{<|]""")
_LONG_NUMBER = re.compile(r"(?<![\w.])\d{6,}(?![\w.])")
_QUOTED_VALUE = re.compile(rf"(?s)[bfru&]{{0,2}}{_QUOTED}")
# The shortest token shape the secrets check knows is 15 characters, none of them a space.
_TOKEN_RUN = re.compile(r"\S{15,}")
_URL_PASSWORD = re.compile(r"(://[^\s:/@\"']{0,80}:)([^\s@/\"'${<%][^\s@/\"']{0,200})(?=@)")
_BEARER = re.compile(r"(?i)(\bbearer\s+)([a-z0-9._~+/-]{16,}=*)")
_SHAPES = [(p, g) for name, p, g in SECRET_PATTERNS if name != "generic_credential_assignment"]
# The whole key, not only the header the secrets check looks for; it may be split over joined string literals.
_PRIVATE_KEY = re.compile(r"""-----BEGIN [A-Z ]{0,40}PRIVATE KEY(?: BLOCK)?-----(?:[A-Za-z0-9+/=\s\\.:,-]|["'][\s+.\\]*["'])*""")
# Too short for a token, and with nothing in it that could stand between a name and a value.
_HARMLESS = re.compile(r"""[\w\s.,'"`$>\[\]!+/*@%&;-]{0,15}""")
_HARMLESS_OR = re.compile(r"(?i)\bor\b")
_ANY_SHAPE = re.compile("|".join(f"(?:{p.pattern})" for p, _g in _SHAPES))
# How each shape starts. Looking for these is much faster; with a shape that is not listed here, every text is matched in full.
_STARTS_WITH = {
    "aws_access_key_id": ("AKIA", "ASIA"), "github_token": ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"), "stripe_key": ("sk_", "pk_"), "private_key_header": ("PRIVATE",), "slack_token": ("xox",),
    "google_api_key": ("AIza",), "gitlab_token": ("glpat-", "glft-", "glso-", "glrt-", "gldt-"), "huggingface_token": ("hf_",), "sendgrid_key": ("SG.",), "digitalocean_token": ("dop_v1_",),
    "shopify_token": ("shpat_", "shpss_", "shpca_", "shppa_"), "linear_api_key": ("lin_api_",), "postman_api_key": ("PMAK-",), "grafana_token": ("glsa_", "glc_"), "anthropic_api_key": ("sk-ant-",),
    "openai_api_key": ("sk-",), "npm_token": ("npm_",), "pypi_token": ("pypi-AgE",), "infisical_service_token": ("st.",),
    "databricks_token": ("dapi",), "rubygems_token": ("rubygems_",), "pulumi_token": ("pul-",), "readme_token": ("rdme_",), "prefect_token": ("pnu_",),
    "shippo_token": ("shippo_",), "scalingo_token": ("tk-us-",), "sentry_token": ("sntry",), "planetscale_token": ("pscale_",), "brevo_token": ("xkeysib-",),
    "perplexity_key": ("pplx-",), "notion_token": ("ntn_",), "heroku_key_v2": ("HRKU-AA",), "age_secret_key": ("AGE-SECRET-KEY-1",), "alibaba_access_key_id": ("LTAI",),
    "dynatrace_token": ("dt0c01.",), "doppler_token": ("dp.pt.",), "clojars_token": ("CLOJARS_",), "cloudflare_origin_ca_key": ("v1.0-",), "atlassian_token": ("ATATT3",),
    "artifactory_key": ("AKCp",), "slack_webhook_url": ("hooks.slack.com",), "slack_app_token": ("xapp-",), "vault_token": ("hvs.", "hvb."), "terraform_cloud_token": (".atlasv1.",),
    "gitlab_token_extra": ("glcbt-", "glffct-", "glimt-", "glagent-", "gloas-", "glptt-", "glsoat-", "GR1348941"), "stripe_restricted_key": ("rk_",),
    "newrelic_key": ("NRAK-", "NRII-", "NRJS-"), "digitalocean_oauth_token": ("doo_v1_", "dor_v1_"), "flyio_token": ("fm1a_", "fm1r_", "fm2_"), "bedrock_api_key": ("ABSK",),
}
_SHAPE_NAMES = [name for name, _p, _g in SECRET_PATTERNS if name != "generic_credential_assignment"]
_SHAPE_STARTS = tuple(start for name in _SHAPE_NAMES for start in _STARTS_WITH[name]) if all(name in _STARTS_WITH for name in _SHAPE_NAMES) else ("",)
_NAMED_KEY = re.compile(r"(?:api|secret|access|private|signing|encryption|auth|client|jwt|master|service)[_-]?key")
_AUTH_GIVEN = re.compile(r"auth[\"'`]?\s*(?:=>|[=:])")


def _may_hold_token(text: str) -> bool:
    if _TOKEN_RUN.search(text) is not None:
        for start in _SHAPE_STARTS:
            if start in text:
                return True
    return False


def _may_name(low: str) -> bool:
    """Whether lower-case text can hold anything the patterns for names look for. Written out, as this runs for every text of every fact."""
    return ("pass" in low or "pwd" in low or "secret" in low or "token" in low or "cred" in low or "bearer" in low or ("://" in low and "@" in low)
            or ("key" in low and _NAMED_KEY.search(low) is not None) or ("auth" in low and _AUTH_GIVEN.search(low) is not None))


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
    if value[0] in "#." and _NAME.search(value) is not None:
        return True             # a page element: `$("#csrfToken")`
    letters = re.sub(r"[^a-z]", "", value.lower())
    if len(letters) >= 4 and value.lstrip("#.").isidentifier() and re.sub(r"[^a-z]", "", name.lower()).endswith(letters):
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


def _hide_in_value(name: str, text: str, start: int, strict: bool, loose: bool = False) -> tuple[str, int]:
    """(the expression at `start` with the literals in it replaced, where it ends). `strict` when the text is known to be what `name`
    is set to; otherwise addresses, sentences and what a value is compared with stay, and the first literal is left to `_NAMED`.
    What is in a list, handed to a call that only finds or makes the value (`loose`), or has a name of its own is hidden when it looks random:
    `token = $("input[name=token]").val()`, `shareToken: {websiteId: "7"}`."""
    out: list[str] = []
    at, limit = start, len(text) if strict else min(len(text), start + 400)
    last = len(text) if strict else min(len(text), limit + 4_000)       # a literal may go on past the limit
    around = [(loose, "")]                      # for each open bracket: (is it such a call, the bracket)
    named = [False]                             # for each: does the value there have a name of its own
    before, word = "", ""                       # what came last: "", "operand" or "sign"; and the last name or literal
    while at < limit:
        m = _PIECE.match(text, at, last)
        piece, kind = m.group(), m.lastgroup
        if m["q"] is not None:
            value = piece[piece.index(m["q"]) + 1:-1]
            lead = text[max(start, at - 40):at]
            keep = not value or _is_plain(name, value) or _NAMES_IT.search(lead) is not None
            if len(around) > 1 and lead.rstrip()[-1:] in ("{", ",", "[") and _IS_KEY.match(text, m.end()) is not None:
                keep = True
            if (around[-1][0] or any(named)) and _RANDOM.fullmatch(value) is None:
                keep = True
            if not strict:
                keep = keep or at == start or lead.rstrip().endswith(("==", "!=")) or _ADDRESS.match(value) is not None
            out.append(piece if keep else f"{m['q']}{REDACTED}{m['q']}")
            before, word = "operand", value
        elif kind == "word":
            if not strict and before == "operand" and piece not in _JOINS and text[at - 1].isspace():
                break
            out.append(REDACTED if strict and _LONG_NUMBER.fullmatch(piece) else piece)
            before, word = "sign" if piece in _JOINS or piece in _STARTS else "operand", piece
        elif kind == "space":
            out.append(piece)
        else:
            if piece in "\"'`":                 # a string without an end holds everything after it
                out.append(piece + REDACTED)
                return "".join(out), last
            if not strict and ((piece in ")]}" and len(around) == 1) or piece == ";" or (piece == "," and len(around) == 1)):
                break
            if piece in "([{":
                lead = text[max(start, at - 40):at]
                call = piece == "(" and before == "operand" and _CONVERTS.search(lead) is None
                around.append((call or piece == "[" or around[-1][0], piece))       # a list: rules such as `password: ["required"]`
                named.append(False)
            elif piece in ")]}" and len(around) > 1:
                around.pop()
                named.pop()
            elif piece == ",":
                named[-1] = False
            elif (piece == ":" or (piece == "=" and text[m.end():m.end() + 1] == ">")) and around[-1][1] in ("{", "["):
                named[-1] = word.lower() not in _HOLDS_VALUE and _NAME.search(word) is None
            out.append(piece)
            before = "operand" if piece in ")]}" else "sign"
        at = m.end()
    return "".join(out), at


def _hide_given(text: str) -> str:
    """`text` with what is anywhere in a value given to a credential's name replaced: `password: x || "..."`."""
    out, at = [], 0
    strings: list[tuple[int, int]] | None = None
    for m in _GIVEN.finditer(text):
        if m.end() < at:
            continue
        if strings is None:
            strings = [s.span() for s in _LITERAL.finditer(text)]
        if any(a <= m.start() and m.end() < b for a, b in strings):
            continue                            # `allowed("ApiKey:create")` gives nothing
        value, end = _hide_in_value(m.group(), text, m.end(), False)
        out += [text[at:m.end()], value]
        at = end
    return "".join((*out, text[at:]))


def _hide_open(text: str) -> str:
    """`text` without the start of a credential whose end was cut off."""
    found = _OPEN_VALUE.search(text)
    if found is None or any(a < found.start(2) < b for a, b in (s.span() for s in _LITERAL.finditer(text))):
        return text                             # the quote closes a string: `"?access_token=" + x`
    return f"{text[:found.start()]}{found.group(1)}{found.group(2)}{REDACTED}"


def redact_text(text: str) -> str:
    """`text` with each credential value in it replaced."""
    return _redact_short(text) if len(text) <= 200 else _redact(text)


@lru_cache(maxsize=16384)          # names and short texts repeat all through a file
def _redact_short(text: str) -> str:
    return _redact(text)


def _redact(text: str) -> str:
    if _HARMLESS.fullmatch(text) and _HARMLESS_OR.search(text) is None:
        return text             # most of what a fact holds
    if "PRIVATE KEY" in text:
        text = _PRIVATE_KEY.sub(REDACTED, text)
    if _may_name(text.lower()):
        text = _HOLDER_CALL.sub(lambda m: m.group("callee") + m.group("open") + _hide_quoted(m.group("args")) if _holds_credentials(m.group("callee")) else m.group(), text)
        text = _NAMED.sub(_named, text)
        text = _NAMED_NUMBER.sub(rf"\1{REDACTED}", text)
        text = _DEFINED.sub(_defined, text)
        text = _hide_given(text)
        text = _hide_open(text)
        text = _USER_AND_PASSWORD.sub(rf"\1\2{REDACTED}\2", text)
        text = _URL_PASSWORD.sub(rf"\1{REDACTED}", text)
        text = _BEARER.sub(rf"\1{REDACTED}", text)
    runs = " ".join(_TOKEN_RUN.findall(text)) if _may_hold_token(text) else ""
    for pattern, group in _SHAPES if runs and _ANY_SHAPE.search(runs) else ():
        text = pattern.sub(lambda m, g=group: m.group().replace(m.group(g), REDACTED), text)
    return text


def redact_value(name: str, value: str) -> str:
    """The source text of what `name` is set to, with any credential in it replaced."""
    name = _INNER_VALUE.sub("", name)
    if _NAME.search(name):
        if _OTHER_STRING.search(value) is not None:
            return REDACTED             # a heredoc or `%q(...)`
        if _NUMBER_VALUE.fullmatch(value.strip()):
            return REDACTED
        return redact_text(_hide_in_value(name.rstrip("\"'`] "), value, 0, True)[0])
    if name.lower().endswith("auth") and value.lstrip()[:1] in ("(", "["):
        return _hide_quoted(value)      # `auth=("user", "...")`
    return redact_text(value)


_INNER_VALUE = re.compile(rf"(?i)\.(?:{'|'.join(sorted(_HOLDS_VALUE))})$")      # `password.value`


def names_credential(name: str) -> bool:
    return _NAME.search(name) is not None


def redact_made(name: str, callee: str, args: str) -> tuple[str, str]:
    """(callee, arguments) of a call that makes what the credential `name` is set to: `String::from("...")`, `"...".strip()`. An
    address or a sentence handed to anything but a conversion stays: `token = post("https://...")`."""
    shown = _hide_in_value(name, callee, 0, True)[0]
    if _CONVERTS.search(callee) is not None:
        return shown, _hide_in_value(name, args, 0, True)[0]
    return shown, _hide_in_value(name, args, 0, True, loose=True)[0]


def redact_args(callee: str, args: str) -> str:
    """Call arguments with credentials replaced; every quoted value is one when the callee sets or holds
    a credential (`set_password("x")`, `Credentials("x", "y")`)."""
    return _hide_quoted(args) if _holds_credentials(callee) else redact_text(args)


_FIELD_NAMES: dict[type, tuple[str, ...]] = {}
# Hashes of redacted text, and words the extractors choose themselves.
_OURS = frozenset(("sha", "signature_sha", "decorators_sha", "confidence", "mode", "form", "kind", "how", "flags", "omitted", "language", "skipped"))


def _walk(item):
    kind = type(item)
    if kind is str:
        return redact_text(item)
    if kind is tuple:
        new = tuple([_walk(x) for x in item])
        return item if all(map(is_, item, new)) else new
    names = _FIELD_NAMES.get(kind)
    if names is None:
        names = _FIELD_NAMES[kind] = tuple(f.name for f in fields(item) if f.name not in _OURS) if is_dataclass(item) else ()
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
