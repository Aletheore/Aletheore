"""Hard-coded credentials must not reach the stored facts or anything rendered from them."""
import json
import re
import sqlite3

import pytest

from aletheore.call_edges import build_call_graph
from aletheore.function_facts import scan, store
from aletheore.function_facts.redact import REDACTED, redact_text, redact_value
from aletheore.function_facts.render import render_pack

_GH = "gh" + "p_" + "0123456789abcdefghijABCDEFGHIJ012345"


@pytest.mark.parametrize("text", [
    'password = "hunter2"', "db_password: str = 'hunter2'", '{"api_key": "hunter2"}', 'config["SECRET"] = "hunter2"',
    'os.getenv("DB_PASSWORD", "hunter2")', 'process.env.JWT_SECRET || "hunter2"', 'process.env.API_TOKEN ?? `hunter2`',
    'if token == "hunter2"', 'client.setPassword("hunter2")', 'JwtConfig(secret = "hunter2")', 'secret => "hunter2"',
    "connect('postgres://app:hunter2@db/prod')", 'char password[] = "hunter2"', 'clientSecret := "hunter2"',
    'headers = {"Authorization": "Bearer hunter2hunter2hunter2"}',
])
def test_credentials_in_source_text_are_replaced(text):
    out = redact_text(text)
    assert "hunter2" not in out and REDACTED in out
    assert redact_text(out) == out


@pytest.mark.parametrize("text", [
    "port = 9000", "password_length = 8", 'max_tokens = "4096"', 'password = os.environ["DB_PASSWORD"]',
    'password = "${DB_PASSWORD}"', 'PASSWORD = "password"', 'INVALID_TOKEN = "Token has expired"',
    'RESET_PASSWORD = "/auth/reset-password"', 'raise ValueError("password too short")', 'type = "password"',
    'token_url = "https://auth.example.com/token"', "verify_password(plain, user.hashed_password)", 'if password == ""',
    'if token == "("', 'while token[0] != "fragment"', 'if token === "--port"', "the link's secret: `claim_key` is checked",
    'api_token: str = "Optional API token; by default the saved one is used"',
])
def test_harmless_text_is_kept(text):
    assert redact_text(text) == text


def test_a_value_is_judged_by_the_name_it_is_set_to():
    assert redact_value("jwtConfig.secret", '"Top Secret"') == f'"{REDACTED}"'
    assert redact_value("jwtConfig.issuer", '"Top Secret"') == '"Top Secret"'
    assert redact_value("API_TOKEN", "make_token()") == "make_token()"


def test_no_credential_reaches_the_store_or_a_pack(tmp_path):
    (tmp_path / "config.py").write_text(
        'SETTINGS = Settings(port=9000, jwt=Jwt(secret="hunter2-value"), db_password="Tr0ub4dor")\n'
        'DB_PASSWORD = "hunter2-value"\nAPI = "' + _GH + '"\nLIMIT = 10\n'
    )
    (tmp_path / "db.py").write_text(
        "from config import DB_PASSWORD\n\n\n"
        'def connect_database(password="Tr0ub4dor"):\n'
        '    if password == "hunter2-value":\n'
        "        raise ValueError(DB_PASSWORD)\n"
        '    return open_connection(password="hunter2-value")\n'
    )
    scan.refresh(tmp_path, build_call_graph(tmp_path))

    files = store.load(tmp_path)
    assert {f.file for f in files} == {"config.py", "db.py"}
    assert "9000" in repr(files)
    raw = "\n".join(
        str(row)
        for path in tmp_path.rglob("*.db")
        for con in [sqlite3.connect(path)]
        for row in con.execute("select * from function_facts")
    )
    packs = "\n".join(render_pack(q, tmp_path) for q in (
        "what port, jwt secret and db password does SETTINGS hold by default", "how does connect_database check the password",
    ))
    for text in (raw, json.dumps([repr(f) for f in files]), packs):
        assert "connect_database" in text and REDACTED in text
        assert "hunter2-value" not in text and "Tr0ub4dor" not in text and _GH not in text


@pytest.mark.parametrize("name,value", [("DB_PASSWORD", "12345678"), ("api_token", "99887766"), ("pin_secret", " 123456 ")])
def test_a_credential_written_as_a_number_is_replaced(name, value):
    assert redact_value(name, value) == REDACTED


@pytest.mark.parametrize("name,value", [("max_token", "4096"), ("port", "12345678"), ("db_password", "DEFAULT_PASSWORD"), ("token", "None")])
def test_limits_other_names_and_references_are_kept(name, value):
    assert redact_value(name, value) == value


@pytest.mark.parametrize("text", ["connect(password=12345678)", "if token == 12345678", '{"api_key": 12345678}', "password: int = 12345678"])
def test_a_numeric_credential_inside_an_expression_is_replaced(text):
    assert "12345678" not in redact_text(text) and REDACTED in redact_text(text)


@pytest.mark.parametrize("text", ["max_tokens=1000000", "token = 4096", "secret = 12345678.5", "token_limit = 12345678"])
def test_a_number_that_is_not_a_credential_is_kept(text):
    assert redact_text(text) == text


def test_extract_repo_returns_redacted_facts(tmp_path):
    from aletheore.function_facts.build import extract_repo

    (tmp_path / "a.py").write_text('class S:\n    db_password: str = "hunter2-value"\n    pin_secret: int = 99887766\n    port: int = 9000\n')
    (tmp_path / "b.c").write_text("#define DB_PASSWORD 12345678\nint f(void) { return 0; }\n")
    text = repr(extract_repo(tmp_path))
    assert "hunter2-value" not in text and "99887766" not in text and "12345678" not in text
    assert "9000" in text and REDACTED in text


@pytest.mark.parametrize("text", ["#define DB_PASSWORD 12345678", "#  define API_TOKEN (12345678UL)", '#define API_TOKEN "hunter2-12345678"'])
def test_a_credential_in_a_quoted_define_is_replaced(text):
    assert "12345678" not in redact_text(text) and REDACTED in redact_text(text)


@pytest.mark.parametrize("text", ["#define MAX_TOKEN 4096", "#define PORT 12345678", "#define DB_PASSWORD DEFAULT_PASSWORD", '#define PASSWORD "password"', "the token 12345678 was seen"])
def test_a_define_that_holds_no_credential_is_kept(text):
    assert redact_text(text) == text


def test_the_cheap_prechecks_let_every_credential_through():
    """`redact_text` skips its patterns when a string cannot match them; this fails if a pattern is added that the skip misses."""
    import re._parser as parser

    from aletheore.function_facts import redact

    words = re.sub(r"[_\-]\]\?", "", redact._WORD)
    for word in ("password", "passwd", "passphrase", "pwd", "secret", "token", "credential", "credentials", "api_key", "secretkey", "access-key", "jwt_key", "pass"):
        assert re.fullmatch(f"(?i){redact._WORD}", word) and redact._may_name(word)
    assert {w for w in re.findall(r"[a-z]{3,}", words)} <= {
        "password", "passwd", "passphrase", "pwd", "secret", "token", "credentials", "api", "access", "private", "signing", "encryption", "auth", "client", "jwt", "master",
        "service", "key", "pass", "ass",      # `pass`, and `Pass` inside a longer name
    }
    for text in ('auth = ("bob", "x")', "auth=['bob', 'x']", "'auth' => ['bob', 'x']", '"auth": ["bob", "x"]', "https://bob:x@example.com", "Authorization: Bearer x"):
        assert redact._may_name(text.lower()), text
    # every shape starts with one of the texts that are looked for first; one that is not listed turns that step off
    assert "" not in redact._SHAPE_STARTS
    for name, (pattern, _group) in zip(redact._SHAPE_NAMES, redact._SHAPES, strict=True):
        if name == "private_key_header":
            continue                                     # replaced as a whole before this step
        samples = {"infisical_service_token": ["st.11111111-2222-3333-4444-555555555555." + "a1" * 16], "slack_token": ["xoxb-" + "a1" * 8], "stripe_key": ["sk_live_" + "a1" * 10], "pypi_token": ["pypi-AgE" + "a1" * 12], "openai_api_key": ["sk-proj-" + "a1" * 12, "sk-" + "a1" * 24],
                   "sendgrid_key": ["SG." + "a" * 22 + "." + "b" * 43], "postman_api_key": ["PMAK-" + "a" * 24 + "-" + "b" * 34], "grafana_token": ["glsa_" + "a" * 32 + "_" + "b" * 8, "glc_" + "a" * 40]}
        a, x = "a" * 400, "1" * 400
        samples.update({
            "rubygems_token": ["rubygems_" + a[:48]], "readme_token": ["rdme_" + a[:70]], "prefect_token": ["pnu_" + a[:36]], "shippo_token": ["shippo_live_" + a[:40]],
            "scalingo_token": ["tk-us-" + a[:48]], "sentry_token": ["sntryu_" + a[:64]], "planetscale_token": ["pscale_tkn_" + a[:32]], "brevo_token": ["xkeysib-" + a[:64] + "-" + a[:16]],
            "perplexity_key": ["pplx-" + a[:48]], "notion_token": ["ntn_" + x[:11] + a[:35]], "heroku_key_v2": ["HRKU-AA" + a[:58]], "age_secret_key": ["AGE-SECRET-KEY-1" + "Q" * 58],
            "dynatrace_token": ["dt0c01." + a[:24] + "." + a[:64]], "doppler_token": ["dp.pt." + a[:43]], "clojars_token": ["CLOJARS_" + a[:60]],
            "cloudflare_origin_ca_key": ["v1.0-" + a[:24] + "-" + a[:146]], "atlassian_token": ["ATATT3" + a[:186]], "artifactory_key": ["AKCp" + a[:69]],
            "slack_webhook_url": ["https://hooks.slack.com/services/" + a[:44]], "slack_app_token": ["xapp-1-A012-1234567890-" + a[:32]], "vault_token": ["hvs." + a[:24], "hvb." + a[:140]],
            "terraform_cloud_token": [a[:14] + ".atlasv1." + a[:60]], "gitlab_token_extra": ["glcbt-1_" + a[:20], "glptt-" + a[:40]], "newrelic_key": ["NRAK-" + a[:27]],
            "digitalocean_oauth_token": ["doo_v1_" + a[:64]], "stripe_restricted_key": ["rk_live_" + a[:24]], "flyio_token": ["fm2_" + a[:100]], "bedrock_api_key": ["ABSK" + a[:110]],
        })
        lengths = (10, 12, 16, 20, 32, 34, 35, 36, 40, 64)
        made = [t for start in redact._STARTS_WITH[name] for n in lengths for t in (start + "a" * n, start + "A" * n, start + "-" + "a" * n)] + samples.get(name, [])  # prefix alone, then a real shape
        found = [t for t in made if pattern.search(t)]
        assert found and all(redact._may_hold_token(t) for t in found), name
    for pattern, _group in redact._SHAPES:
        if "PRIVATE KEY" not in pattern.pattern:
            assert parser.parse(pattern.pattern, pattern.flags).getwidth()[0] >= 15 and " " not in pattern.pattern and r"\s" not in pattern.pattern


@pytest.mark.parametrize(
    "text,secret",
    [
        ('password ||= "hunter2"', "hunter2"),
        ('password ??= "hunter2"', "hunter2"),
        ('password &&= "hunter2"', "hunter2"),
        ('password += "hunter2"', "hunter2"),
        ('PWD OR "s3cr3t"', "s3cr3t"),
        ('pwd\tor "s3cr3t"', "s3cr3t"),
    ],
)
def test_compound_assignments_and_case_or_whitespace_or_are_redacted(text, secret):
    redacted = redact_text(text)
    assert secret not in redacted
    assert REDACTED in redacted
