import base64
import json
import random
import secrets
import string

import pytest

import aletheore.secrets as secrets_module
from aletheore.secrets import _is_likely_placeholder, find_secrets, load_secrets_baseline
from tests.symlinks import symlink_or_skip

_ALNUM_ALPHABET = string.ascii_letters + string.digits
_BASE64URL_ALPHABET = _ALNUM_ALPHABET + "-_"


def _random_token(rng: random.Random, length: int, alphabet: str = _ALNUM_ALPHABET) -> str:
    return "".join(rng.choice(alphabet) for _ in range(length))


def _macaroon_header(host: str) -> str:
    """The stable part of a PyPI publish token: base64url of the macaroon's
    first bytes (0x02 0x01), the host's length and the host itself. Kept here
    rather than spelled out per host so the TestPyPI case shows what differs."""
    blob = bytes([0x02, 0x01, len(host)]) + host.encode()
    return base64.urlsafe_b64encode(blob).decode().rstrip("=")



@pytest.mark.parametrize(
    ("pattern_name", "prefix_parts", "lengths", "alphabet", "separator"),
    [
        ("gitlab_token", ("gl", "pat-"), (20,), string.ascii_letters + string.digits + "_-", ""),
        ("gitlab_token", ("gl", "ft-"), (20,), string.ascii_letters + string.digits + "_-", ""),
        ("gitlab_token", ("gl", "so-"), (20,), string.ascii_letters + string.digits + "_-", ""),
        ("gitlab_token", ("gl", "rt-"), (20,), string.ascii_letters + string.digits + "_-", ""),
        ("gitlab_token", ("gl", "dt-"), (20,), string.ascii_letters + string.digits + "_-", ""),
        ("huggingface_token", ("h", "f_"), (34,), string.ascii_letters + string.digits, ""),
        ("sendgrid_key", ("S", "G."), (22, 43), string.ascii_letters + string.digits + "_-", "."),
        ("digitalocean_token", ("dop", "_v1_"), (64,), string.hexdigits[:16], ""),
        ("shopify_token", ("shp", "at_"), (32,), string.hexdigits[:16], ""),
        ("shopify_token", ("shp", "ss_"), (32,), string.hexdigits[:16], ""),
        ("shopify_token", ("shp", "ca_"), (32,), string.hexdigits[:16], ""),
        ("shopify_token", ("shp", "pa_"), (32,), string.hexdigits[:16], ""),
        ("linear_api_key", ("lin", "_api_"), (40,), _ALNUM_ALPHABET, ""),
        ("postman_api_key", ("PM", "AK-"), (24, 34), string.hexdigits[:16], "-"),
        # Fixed-length vendor tokens from the gitleaks catalog.
        ("databricks_token", ("dap", "i"), (32,), string.hexdigits[:16], ""),
        ("rubygems_token", ("ruby", "gems_"), (48,), string.hexdigits[:16], ""),
        ("pulumi_token", ("pu", "l-"), (40,), string.hexdigits[:16], ""),
        ("readme_token", ("rd", "me_"), (70,), string.ascii_lowercase + string.digits, ""),
        ("prefect_token", ("pn", "u_"), (36,), _ALNUM_ALPHABET, ""),
        ("shippo_token", ("shi", "ppo_live_"), (40,), string.hexdigits[:16], ""),
        ("shippo_token", ("shi", "ppo_test_"), (40,), string.hexdigits[:16], ""),
        ("scalingo_token", ("tk-", "us-"), (48,), _BASE64URL_ALPHABET, ""),
        ("brevo_token", ("xkey", "sib-"), (64, 16), string.hexdigits[:16], "-"),
        ("perplexity_key", ("pp", "lx-"), (48,), _ALNUM_ALPHABET, ""),
        ("heroku_key_v2", ("HRK", "U-AA"), (58,), _BASE64URL_ALPHABET, ""),
        ("age_secret_key", ("AGE-SEC", "RET-KEY-1"), (58,), "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L", ""),
        ("alibaba_access_key_id", ("LT", "AI"), (20,), _ALNUM_ALPHABET, ""),
        ("dynatrace_token", ("dt0", "c01."), (24, 64), _ALNUM_ALPHABET, "."),
        ("doppler_token", ("dp", ".pt."), (43,), _ALNUM_ALPHABET, ""),
        ("clojars_token", ("CLOJ", "ARS_"), (60,), string.ascii_lowercase + string.digits, ""),
        ("cloudflare_origin_ca_key", ("v1", ".0-"), (24, 146), string.hexdigits[:16], "-"),
        ("atlassian_token", ("ATA", "TT3"), (186,), _BASE64URL_ALPHABET, ""),
        ("artifactory_key", ("AK", "Cp"), (69,), _ALNUM_ALPHABET, ""),
        ("newrelic_key", ("NR", "AK-"), (27,), _ALNUM_ALPHABET, ""),
        ("digitalocean_oauth_token", ("do", "o_v1_"), (64,), string.hexdigits[:16], ""),
        ("digitalocean_oauth_token", ("do", "r_v1_"), (64,), string.hexdigits[:16], ""),
    ],
)
def test_provider_token_detection_and_near_misses(
    tmp_path, pattern_name, prefix_parts, lengths, alphabet, separator
):
    repo = tmp_path / "repo"
    repo.mkdir()
    parts = ["".join(secrets.choice(alphabet) for _ in range(length)) for length in lengths]
    value = "".join(prefix_parts) + separator.join(parts)
    (repo / "config.txt").write_text(
        f"x = {value}\n"
        f"https://example.org/{value}\n"
        f"x = {value[:-1]}\n"
        f"x = {value}A\n"
        f"x = prefix_{value}\n"
        "hf_model = 1\n"
        f"API_TOKEN = {value}\n"
    )
    findings = find_secrets(repo)["findings"]
    assert [(f["line"], f["pattern"]) for f in findings] == [
        (1, pattern_name), (2, pattern_name), (7, pattern_name)
    ]
    assert all(f["match_preview"].startswith("sha256:") for f in findings)
    assert all(value not in f["match_preview"] for f in findings)


def test_infisical_service_token_detection_and_redaction(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    token = "st.123e4567-e89b-12d3-a456-426614174000.0123456789abcdef0123456789abcdef"
    (repo / "config.txt").write_text(
        f"INFISICAL_TOKEN={token}\n"
        f"https://example.org/{token}\n"
        f"{token[:-1]}\n"
        f"{token}x\n"
        "st.not-a-uuid.0123456789abcdef0123456789abcdef\n"
        "st.123e4567-e89b-12d3-a456-426614174000.0123456789abcdef\n"
    )

    findings = find_secrets(repo)["findings"]

    assert [(finding["line"], finding["pattern"]) for finding in findings] == [
        (1, "infisical_service_token"),
        (2, "infisical_service_token"),
    ]
    assert all(finding["match_preview"].startswith("sha256:") for finding in findings)
    assert all(token not in finding["match_preview"] for finding in findings)


def test_grafana_service_account_and_cloud_tokens(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    rng = random.Random(42)
    hex_alphabet = string.hexdigits[:16]
    b64_alphabet = _ALNUM_ALPHABET + "+/"

    glsa_body = _random_token(rng, 32, _ALNUM_ALPHABET)
    glsa_sig = _random_token(rng, 8, hex_alphabet)
    glsa_token = "".join(("gl", "sa_")) + f"{glsa_body}_{glsa_sig}"

    glc_body = _random_token(rng, 48, b64_alphabet)
    glc_token = "".join(("gl", "c_")) + f"{glc_body}=="

    glc_too_short = "".join(("gl", "c_")) + _random_token(rng, 31, b64_alphabet)
    glc_too_long = "".join(("gl", "c_")) + _random_token(rng, 401, b64_alphabet)

    (repo / "config.txt").write_text(
        f"x = {glsa_token}\n"
        f"x = {glc_token}\n"
        f"x = {glsa_token[:-1]}\n"
        f"x = {glsa_token}a\n"
        f"x = my_{glsa_token}\n"
        f"x = {glsa_token[:-1]}z\n"
        f"x = {glc_too_short}\n"
        f"x = {glc_too_long}\n"
        f"x = my_{glc_token}\n"
        f"API_TOKEN = {glc_token}\n"
    )
    findings = find_secrets(repo)["findings"]
    assert [(f["line"], f["pattern"]) for f in findings] == [
        (1, "grafana_token"),
        (2, "grafana_token"),
        (10, "grafana_token"),
    ]
    assert all(f["match_preview"].startswith("sha256:") for f in findings)
    assert all(glsa_token not in f["match_preview"] and glc_token not in f["match_preview"] for f in findings)


def test_find_secrets_detects_aws_key(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')

    result = find_secrets(repo)

    assert result["scanned_files"] == 1
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["path"] == "config.py"
    assert finding["line"] == 1
    assert finding["pattern"] == "aws_access_key_id"
    assert finding["likely_placeholder"] is False


def test_find_secrets_detects_anthropic_api_key(tmp_path):
    """Anthropic keys use `sk-ant-`, which has its own pattern (issue #1362)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    # Assembled at runtime so no key-shaped literal is committed.
    key = "-".join(("sk", "ant", "api03", "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"))
    (repo / "config.py").write_text(f'x = "{key}"\n')
    result = find_secrets(repo)
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["path"] == "config.py"
    assert finding["line"] == 1
    assert finding["pattern"] == "anthropic_api_key"
    assert finding["likely_placeholder"] is False


def test_find_secrets_detects_openai_project_key(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    key = "-".join(("sk", "proj", "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"))
    (repo / "config.py").write_text(f'x = "{key}"\n')
    result = find_secrets(repo)
    assert len(result["findings"]) == 1
    assert result["findings"][0]["pattern"] == "openai_api_key"


def test_find_secrets_detects_legacy_openai_key(tmp_path):
    """The older form is `sk-` plus 48 characters, without a `proj-` segment."""
    repo = tmp_path / "repo"
    repo.mkdir()
    body = "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5oQ7sUdF9hJ1l"
    assert len(body) == 48, body
    (repo / "config.py").write_text(f'x = "{"sk"}-{body}"\n')
    result = find_secrets(repo)
    assert len(result["findings"]) == 1
    assert result["findings"][0]["pattern"] == "openai_api_key"


def test_find_secrets_detects_a_legacy_key_before_a_separator(tmp_path):
    """A key followed by `-`/`_` is still a key (review follow-up).

    The trailing boundary must reject a 49+ alphanumeric run (which would be
    truncated), but not a separator: `sk-<48>-backup` is redacted rather than
    leaking the whole value.
    """
    body = "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5oQ7sUdF9hJ1l"
    assert len(body) == 48, body
    for index, suffix in enumerate(("-backup", "_backup")):
        repo = tmp_path / f"case{index}"
        repo.mkdir()
        (repo / "config.py").write_text(f'x = "sk-{body}{suffix}"\n')
        result = find_secrets(repo)
        assert len(result["findings"]) == 1, (suffix, result["findings"])
        assert result["findings"][0]["pattern"] == "openai_api_key"


def test_find_secrets_keeps_stripe_keys_distinct_from_openai(tmp_path):
    """Stripe's `sk_live_` must keep its own pattern; it is not an OpenAI key."""
    repo = tmp_path / "repo"
    repo.mkdir()
    # Stripe's separator is an underscore; assembled so the scanner sees no key.
    key = "_".join(("sk", "live", "AbCdEfGhIjKlMnOpQrStUvWx"))
    (repo / "config.py").write_text(f'x = "{key}"\n')
    result = find_secrets(repo)
    assert len(result["findings"]) == 1
    assert result["findings"][0]["pattern"] == "stripe_key"


def test_find_secrets_detects_openai_service_account_keys(tmp_path):
    """Purpose segments other than `proj-` are OpenAI keys too (review finding 2)."""
    body = "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5oQ7sUdF9hJ1l"
    for purpose in ("svcacct", "admin"):
        repo = tmp_path / purpose
        repo.mkdir()
        key = "-".join(("sk", purpose, body))
        (repo / "config.py").write_text(f'x = "{key}"\n')
        result = find_secrets(repo)
        assert len(result["findings"]) == 1, (purpose, result["findings"])
        assert result["findings"][0]["pattern"] == "openai_api_key"


def test_find_secrets_does_not_truncate_a_longer_sk_run(tmp_path):
    """A 49+ character run is not a legacy 48-character key (review finding 1).

    Without a trailing boundary the pattern matched the first 48 characters and
    reported a false positive, redacting only part of the token.
    """
    body = "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5oQ7sUdF9hJ1l"
    assert len(body) == 48, body
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text(f'x = "sk-{body}X"\n')
    result = find_secrets(repo)
    assert result["findings"] == []


def test_find_secrets_does_not_match_a_truncated_sk_prefix(tmp_path):
    """`sk-` with nothing after it is not a credential."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text(f'x = "{"sk"}-ant-"\n')
    result = find_secrets(repo)
    assert result["findings"] == []


def test_find_secrets_handles_a_relative_repo_path(tmp_path, monkeypatch):
    # Real bug (PR #985): root_len was computed from str(repo_path) without
    # resolving to absolute first. With a relative "." repo_path, pathlib's
    # own walk drops the "./" prefix (str(path) == "config.py", not
    # "./config.py"), so slicing off len(".") + 1 == 2 chars cut into the
    # real filename and corrupted both the cache key and the finding's own
    # "path" field. Not reachable via scan_repository today (every caller
    # resolves repo_path to absolute first - see detect_languages' identical
    # fix, applied in the same PR), but find_secrets is public with no such
    # guard of its own.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    monkeypatch.chdir(repo)

    from pathlib import Path

    result = find_secrets(Path("."))

    assert result["scanned_files"] == 1
    assert len(result["findings"]) == 1
    assert result["findings"][0]["path"] == "config.py"


def test_find_secrets_respects_ignored_paths_from_config(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    vendor = repo / "vendor"
    vendor.mkdir()
    (vendor / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    (repo / "real.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    (repo / ".aletheore.json").write_text(json.dumps({"ignored_paths": ["vendor/**"]}))

    result = find_secrets(repo)

    paths = {finding["path"] for finding in result["findings"]}
    assert paths == {"real.py"}


def test_find_secrets_redacts_the_match(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')

    result = find_secrets(repo)

    preview = result["findings"][0]["match_preview"]
    assert "AKIAABCDEFGHIJKLMNOP" not in preview
    # Previously this asserted the preview started with "AKIA" and ended with
    # "MNOP" - i.e. that four real leading and four real trailing characters
    # of the credential were published. That is the leak the salted hash
    # replaced, so the assertion is now the inverse.
    assert preview.startswith("sha256:")
    assert "AKIA" not in preview
    assert "MNOP" not in preview


def test_find_secrets_flags_test_fixture_paths_as_likely_placeholder(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tests" / "fixtures").mkdir(parents=True)
    (repo / "tests" / "fixtures" / "sample.py").write_text(
        'STRIPE_KEY = "sk_test_00000000000000000000"\n'
    )

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_does_not_downgrade_a_real_looking_secret_under_a_test_path(tmp_path):
    # A path substring used to be sufficient on its own - a genuine, random
    # high-entropy key committed under tests/fixtures/ (a plausible place to
    # accidentally leak a real one) was silently marked likely_placeholder
    # regardless of what the value actually looked like.
    repo = tmp_path / "repo"
    (repo / "tests" / "fixtures").mkdir(parents=True)
    (repo / "tests" / "fixtures" / "sample.py").write_text(
        'AWS_KEY = "AKIAQZRJTMXPLDVWKNBS"\n'
    )

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is False


def test_find_secrets_flags_a_documented_example_value_under_a_test_path(tmp_path):
    # AWS's own docs use AKIAIOSFODNN7EXAMPLE - a value-shape marker should
    # still catch this even though it isn't a low-entropy repeated string.
    repo = tmp_path / "repo"
    (repo / "tests" / "fixtures").mkdir(parents=True)
    (repo / "tests" / "fixtures" / "sample.py").write_text(
        'AWS_KEY = "AKIAIOSFODNN7EXAMPLE"\n'
    )

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_flags_a_documented_example_value_outside_a_test_path(tmp_path):
    # Same AKIAIOSFODNN7EXAMPLE value as above, but in a README at the repo
    # root - the single most common place a student README pastes AWS's own
    # setup-docs example key, and nowhere near a path containing
    # "test"/"example"/"fixture"/"mock". The module docstring for
    # PLACEHOLDER_VALUE_MARKERS claims this is caught "independent of where
    # the file lives" - this is the case that claim was never actually true
    # for, since _is_likely_placeholder gates every value-shape check behind
    # a path check first.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("Example AWS creds from the docs:\nAKIAIOSFODNN7EXAMPLE\n")

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_flags_a_hand_typed_repeated_pattern_as_placeholder(tmp_path):
    # A student hand-typing a fake example key (or padding one out) tends to
    # repeat a short unit rather than produce true randomness - this value
    # contains no PLACEHOLDER_VALUE_MARKERS word and has high raw Shannon
    # entropy (the character alphabet is diverse), so neither existing check
    # catches it, even though "abcdefghij1234567890" repeated twice is about
    # as far from a real credential generator's output as a value can get.
    repo = tmp_path / "repo"
    repo.mkdir()
    # 48 chars total (at, not past, _SYNTHETIC_REPETITION_MAX_LENGTH) -
    # long enough to demonstrate the repetition signal, short enough to
    # stay within the length range that signal is actually reliable for
    # (see that constant's own comment: past it, a genuinely random
    # value's own alphabet-entropy compression floor drops below the
    # threshold too, on real values this same length-unbounded pattern
    # can just as easily match).
    (repo / "README.md").write_text(
        "OPENAI_API_KEY=sk-proj-abcdefghij1234567890abcdefghij1234567890\n"
    )

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_does_not_flag_a_genuinely_random_secret_as_repeated(tmp_path):
    # Guards the new repetition check against the false-negative risk it
    # introduces: a real secret must never accidentally look "repeated"
    # just because it happens to contain some structure. This one repeats
    # no substring and isn't in any PLACEHOLDER_PATH_MARKERS-flagged path.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text(
        'API_KEY = "RL9hCO7ulHXlasHeRNJ24lFwlUgDIj86dJMMYTSu"\n'
    )

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is False


def test_find_secrets_does_not_flag_a_long_genuinely_random_secret_as_repeated(tmp_path):
    # Real bug found via audit: _SYNTHETIC_REPETITION_RATIO_THRESHOLD was
    # only ever empirically validated for the 16-44 char range its own
    # comment names. generic_credential_assignment's value group has no
    # upper length bound at all, so a long real secret (a JWT, a long
    # API token, any base64 blob 100+ chars) reaches the same
    # compression-ratio check. Past a certain length, ANY genuinely
    # random value's own alphabet-entropy compression floor drops below
    # the 1.1 threshold too - basic information theory (a ~64-94 symbol
    # charset carries under 8 bits of entropy per byte), nothing to do
    # with actual repetition. Confirmed directly: every one of 500
    # independently-generated 120-char random values tripped the old
    # check, every one of them a false "looks synthetic" verdict that
    # would have hidden a real secret from every consumer of
    # likely_placeholder (the dashboard, PR comments, MCP tool results,
    # CLI/history reporting all filter findings on this flag).
    repo = tmp_path / "repo"
    repo.mkdir()
    long_random_secret = (
        "aZ9x7Qm3Lp2Nv8Rk1Wt4Yb6Hc0Fd5Jg7Ke9Ma2Ni4Ob6Pq8Sr1Tu3Vw5Xy7"
        "Za9Bc1De3Fg5Hi7Jk9Lm1No3Pq5Rs7Tu9Vw1Xy3Za5Bc7De9Fg1Hi3Jk5Lm7"
    )
    repo_file = repo / "config.py"
    repo_file.write_text(f'API_TOKEN = "{long_random_secret}"\n')

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is False


def test_find_secrets_scans_a_very_large_single_line_and_redacts_the_full_value(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    value = "A7b9c2D4e6F8" * 100_000
    (repo / "settings.env").write_text(f"API_KEY={value}\n", encoding="utf-8")

    findings = find_secrets(repo)["findings"]

    finding, = findings
    assert finding["pattern"] == "generic_credential_assignment"
    assert finding["line"] == 1
    assert finding["match_preview"] == secrets_module._redact(
        value, "settings.env:generic_credential_assignment",
    )
    assert value not in finding["match_preview"]
    assert finding["likely_placeholder"] is False


def test_find_secrets_preserves_universal_cr_line_boundaries(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.env").write_bytes(
        b"ordinary text\rpassword: mysecretvalue1234567890\rAPI_KEY=abcdefghijklmnopqrstuvwx1234\r\n"
    )

    findings = find_secrets(repo)["findings"]

    assert [(item["line"], item["pattern"]) for item in findings] == [
        (2, "generic_credential_assignment"),
        (3, "generic_credential_assignment"),
    ]


def test_value_looks_synthetically_repeated_is_scoped_to_a_validated_length_range():
    # Direct unit-level check of the fix: the genuinely-repeated 48-char
    # value from the hand-typed-pattern test above still trips the
    # check (within the validated range), but the same repeated unit
    # extended well past _SYNTHETIC_REPETITION_MAX_LENGTH no longer
    # does - past that length this signal isn't reliable enough to
    # trust either way, so it defers to every other placeholder signal
    # instead of guessing.
    from aletheore.secrets import _value_looks_synthetically_repeated

    short_repeated = "abcdefghij1234567890abcdefghij1234567890"  # 41 chars
    assert _value_looks_synthetically_repeated(short_repeated) is True

    long_repeated = "abcdefghij1234567890" * 10  # 210 chars, same repeated unit
    assert _value_looks_synthetically_repeated(long_repeated) is False


def test_find_secrets_does_not_flag_a_genuinely_random_hex_secret_as_repeated(tmp_path):
    # Real bug found via audit: _SYNTHETIC_REPETITION_MAX_LENGTH's own
    # measurement used a ~64-94 symbol alphabet, but hex (0-9a-f, 16
    # symbols - SHA/MD5 digests, many session tokens and API keys) is a
    # much narrower, extremely common real secret alphabet with under 4
    # bits of entropy per byte. A genuinely random hex string reaches the
    # same alphabet-entropy compression floor at a far shorter length -
    # confirmed directly, 82-98% of genuinely random 42-44 char hex
    # values (well within the general 48-char cutoff) tripped the old
    # check, not a rare tail.
    repo = tmp_path / "repo"
    repo.mkdir()
    # 44 hex chars, real hex digits only (no g-z letters) - a plausible
    # SHA1-adjacent token length.
    random_hex_secret = "3f8a92cd15b607e4a1d9884fbc02e77fa6819d3c5b0e2481"[:44]
    (repo / "config.py").write_text(f'API_TOKEN = "{random_hex_secret}"\n')

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is False


def test_value_looks_synthetically_repeated_hex_is_scoped_to_a_shorter_validated_range():
    from aletheore.secrets import _value_looks_synthetically_repeated

    # A genuinely repeated hex unit at exactly the hex-specific cutoff
    # (36 chars) must still be caught.
    short_repeated_hex = "abc123" * 6  # 36 chars, repeated unit
    assert _value_looks_synthetically_repeated(short_repeated_hex) is True

    # The same repeated unit extended past _HEX_ALPHABET_MAX_LENGTH defers
    # to every other placeholder signal instead of guessing from a
    # compression ratio that's no longer reliable for this alphabet.
    long_repeated_hex = "abc123" * 10  # 60 chars, same repeated unit
    assert _value_looks_synthetically_repeated(long_repeated_hex) is False

    # A non-hex value of the same length is unaffected by the hex-specific
    # cutoff - it's still judged against the general 48-char one.
    long_repeated_non_hex = "abcxyz" * 10  # 60 chars, contains non-hex letters
    assert _value_looks_synthetically_repeated(long_repeated_non_hex) is False


def test_find_secrets_does_not_flag_a_genuinely_random_jwt_shaped_secret(tmp_path):
    # Real bug found via audit: the segment-length gate in
    # _value_looks_like_an_identifier_reference doesn't actually
    # distinguish a real identifier chain (config.SECRET_KEY) from a
    # random dotted credential of similar shape - a JWT
    # (header.payload.signature) has no dots inside a segment and each
    # segment is well under the 32-char cap, so it satisfies every
    # existing check purely by chance whenever none of its segments
    # happens to contain a "-" (the one base64url character this check's
    # own regex excludes). Confirmed directly: ~58-60% of genuinely
    # random JWT-shaped values were misclassified likely_placeholder=True
    # by this check alone - the common case, not a rare tail, for
    # exactly the kind of long-lived credential this scanner most needs
    # to catch.
    repo = tmp_path / "repo"
    repo.mkdir()
    # Alphanumeric-only segments (no "-"), each at most
    # _IDENTIFIER_SEGMENT_MAX_LENGTH (32) chars - this is the exact
    # vulnerable shape: short enough that the pre-existing segment-length
    # gate alone doesn't exclude it (a longer, more claim-heavy real JWT
    # payload segment would already fail that check regardless of this
    # fix, and so wouldn't actually exercise the gap).
    jwt_shaped_secret = (
        "eyJhbGciOiJIUzI1NiJ9"
        ".eyJzdWIiOiJ1c2VyMTIzIn0"
        ".a1B2c3D4e5F6g7H8i9J0kLmNoPqRsTuV"
    )
    (repo / "config.py").write_text(f'ACCESS_TOKEN = "{jwt_shaped_secret}"\n')

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is False


def test_value_looks_like_an_identifier_reference_still_matches_real_examples():
    # Must not regress while fixing the case above: every one of this
    # file's own real, empirically-validated false-positive examples
    # (RestSharp's OAuth2 authenticators, client-go's kubeconfig merging,
    # Django's own salted_hmac()) must still be recognized - none of them
    # contain a digit, so the new digit check doesn't touch them.
    from aletheore.secrets import _value_looks_like_an_identifier_reference

    assert _value_looks_like_an_identifier_reference("config.SECRET_KEY") is True
    assert _value_looks_like_an_identifier_reference("TokenRequest.ClientSecret") is True
    assert _value_looks_like_an_identifier_reference("settings.SECRET_KEY") is True
    assert _value_looks_like_an_identifier_reference("configAuthInfo.Password") is True

    # A dotted value containing a digit anywhere is no longer classified
    # as an identifier reference by this check - biased toward stricter,
    # since this check silently downgrades a finding regardless of path.
    assert _value_looks_like_an_identifier_reference("oauth2Client.secret") is False


def test_find_secrets_recognizes_stripes_own_published_test_key(tmp_path):
    # sk_test_4eC39HqLyjWDarjtT1zdp7dc is Stripe's own documentation
    # example key (developer docs, countless tutorials) - genuinely
    # high-entropy and non-repeating, so neither the marker-word nor the
    # repetition check catches it. It's specific enough (an exact,
    # official, publicly known value) to recognize directly rather than
    # try to generalize a pattern for it.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.md").write_text("stripe test key: sk_test_4eC39HqLyjWDarjtT1zdp7dc\n")

    result = find_secrets(repo)

    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_detects_github_token_and_private_key_header(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.env").write_text("TOKEN=ghp_" + "a" * 36 + "\n")
    (repo / "id_rsa").write_text("-----BEGIN RSA PRIVATE KEY-----\nMIIBogIBAAJ...\n")

    result = find_secrets(repo)

    patterns_found = {f["pattern"] for f in result["findings"]}
    assert "github_token" in patterns_found
    assert "private_key_header" in patterns_found


def test_find_secrets_flags_a_test_tls_certificate_as_likely_placeholder(tmp_path):
    # Found by running find_secrets() against real open-source repos
    # (security-scanner-benchmark's real-repo validation run): axios's and
    # gin's own committed TLS test certificates (tests/unit/adapters/key.pem,
    # testdata/certificate/key.pem) were reported as live findings despite
    # sitting at an unambiguously test-suggestive path. Root cause: the
    # path-gated entropy check treats private_key_header's "value" as the
    # fixed "-----BEGIN ... PRIVATE KEY-----" header line, whose entropy
    # (~3.3-3.5) sits just above _LOW_ENTROPY_THRESHOLD (3.0) regardless of
    # whether the key behind it is real or a throwaway test fixture - so the
    # entropy check could never fire for this pattern. Path is now treated
    # as sufficient on its own for private_key_header, same as the
    # marker-word and repetition checks are for every pattern.
    repo = tmp_path / "repo"
    (repo / "tests" / "fixtures").mkdir(parents=True)
    (repo / "tests" / "fixtures" / "key.pem").write_text(
        "-----BEGIN RSA PRIVATE KEY-----\nMIIBogIBAAJ...\n-----END RSA PRIVATE KEY-----\n"
    )

    result = find_secrets(repo)

    assert result["findings"][0]["pattern"] == "private_key_header"
    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_does_not_downgrade_a_private_key_header_outside_a_test_path(tmp_path):
    # Companion to the test above: private_key_header's new "path is
    # sufficient" rule must stay gated behind path_suggests_placeholder,
    # same as every other pattern - a real key committed at a normal path
    # (no test/fixture/mock/example marker), with a real base64 body
    # following its header, must still be reported live.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "id_rsa").write_text(
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIBogIBAAJBAMYyESZLdNb8DPh2SXP0h9E5cLXCwd6P8XkYzWuJZR3kV0Cw6R7X\n"
        "-----END RSA PRIVATE KEY-----\n"
    )

    result = find_secrets(repo)

    assert result["findings"][0]["pattern"] == "private_key_header"
    assert result["findings"][0]["likely_placeholder"] is False


def test_find_secrets_flags_a_private_key_header_with_no_body_as_likely_placeholder(tmp_path):
    # Found by running find_secrets() against real open-source repos
    # (security-scanner-benchmark's real-repo validation run): okhttp's own
    # HeldCertificate.kt - the source of its privateKeyPkcs8Pem()/
    # privateKeyPkcs1Pem() PEM-formatting functions - matched
    # private_key_header at a normal (non-test) path even though there's no
    # actual key material nearby, just code building the header/footer
    # strings around a key computed elsewhere. A real embedded key always
    # has a base64 body between BEGIN/END; boilerplate string-building code
    # doesn't, so a missing body is now sufficient to flag a placeholder
    # regardless of path - same tier as the marker-word check.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "HeldCertificate.kt").write_text(
        'fun privateKeyPkcs8Pem(): String = buildString {\n'
        '  append("-----BEGIN PRIVATE KEY-----\\n")\n'
        '  encodeBase64Lines(keyPair.private.encoded.toByteString())\n'
        '  append("-----END PRIVATE KEY-----\\n")\n'
        "}\n"
    )

    result = find_secrets(repo)

    assert result["findings"][0]["pattern"] == "private_key_header"
    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_recognizes_a_key_body_wrapped_in_comment_markup(tmp_path):
    # Guards the no-body check against a false positive of its own: a real
    # key body quoted inside a doc comment or markdown table (the real
    # shape found in okhttp's own changelog and KDoc comments during the
    # real-repo validation run) is still a real body, just prefixed with
    # " * " or "|" on each line - the body-detection regex must search
    # past that prefix rather than requiring the line to be pure base64.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "Certs.kt").write_text(
        "  /**\n"
        "   * ```\n"
        "   * -----BEGIN PRIVATE KEY-----\n"
        "   * MIIBogIBAAJBAMYyESZLdNb8DPh2SXP0h9E5cLXCwd6P8XkYzWuJZR3kV0Cw6R7X\n"
        "   * -----END PRIVATE KEY-----\n"
        "   * ```\n"
        "   */\n"
    )

    result = find_secrets(repo)

    assert result["findings"][0]["pattern"] == "private_key_header"
    assert result["findings"][0]["likely_placeholder"] is False


def test_find_secrets_detects_dsa_encrypted_and_pgp_private_keys(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    body = "MIIBogIBAAJBAMYyESZLdNb8DPh2SXP0h9E5cLXCwd6P8XkYzWuJZR3kV0Cw6R7X"
    (repo / "dsa.pem").write_text(
        f"-----BEGIN DSA PRIVATE KEY-----\n{body}\n-----END DSA PRIVATE KEY-----\n"
    )
    (repo / "encrypted.pem").write_text(
        f"-----BEGIN ENCRYPTED PRIVATE KEY-----\n{body}\n-----END ENCRYPTED PRIVATE KEY-----\n"
    )
    (repo / "gpg.asc").write_text(
        "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
        "Version: GnuPG v2\n"
        "Comment: release key\n"
        "Charset: UTF-8\n"
        "Hash: SHA256\n"
        "\n"
        f"{body}\n"
        "-----END PGP PRIVATE KEY BLOCK-----\n"
    )
    (repo / "public.asc").write_text(
        f"-----BEGIN PGP PUBLIC KEY BLOCK-----\n\n{body}\n-----END PGP PUBLIC KEY BLOCK-----\n"
    )

    result = find_secrets(repo)
    by_file = {f["path"]: f for f in result["findings"]}

    assert set(by_file) == {"dsa.pem", "encrypted.pem", "gpg.asc"}
    for name in ("dsa.pem", "encrypted.pem", "gpg.asc"):
        assert by_file[name]["pattern"] == "private_key_header"
        assert by_file[name]["likely_placeholder"] is False


def test_find_secrets_flags_pgp_header_without_body_as_likely_placeholder(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "armor.py").write_text(
        'HEADER = "-----BEGIN PGP PRIVATE KEY BLOCK-----"\n'
        'FOOTER = "-----END PGP PRIVATE KEY BLOCK-----"\n'
    )

    result = find_secrets(repo)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["pattern"] == "private_key_header"
    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_flags_a_property_reference_as_likely_placeholder(tmp_path):
    # Found by running find_secrets() against real open-source repos
    # (security-scanner-benchmark's real-repo validation run), independently
    # in three unrelated codebases: RestSharp's C# OAuth2 authenticators
    # (`["client_secret"] = TokenRequest.ClientSecret`), client-go's Go
    # kubeconfig merging (`mergedConfig.Password = configAuthInfo.Password`),
    # and Django's own Python salted_hmac() (`secret = settings.SECRET_KEY`).
    # None of these assign a literal credential - they pass an existing
    # variable/property value through - but generic_credential_assignment's
    # value class includes "." (to support real self.PASSWORD=/cfg.API_KEY=
    # shapes), so a dotted property reference matched as if it were one.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "auth.py").write_text('secret = settings.SECRET_KEY\n')

    result = find_secrets(repo)

    assert result["findings"][0]["pattern"] == "generic_credential_assignment"
    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_does_not_flag_a_real_dotted_credential_value_as_a_property_reference(tmp_path):
    # Guards the property-reference check above against the false-negative
    # risk it introduces: Google AI Studio's newer key format is itself a
    # real, two-segment dotted value ("AQ.<random>") - it must not get
    # swept up by the same heuristic that catches TokenRequest.ClientSecret.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text(
        "GEMINI_API_KEY=AQ.NotARealKey0123456789ABCDEFGHIJKLMNOPqrstuv\n"
    )

    result = find_secrets(repo)

    assert result["findings"][0]["pattern"] == "generic_credential_assignment"
    assert result["findings"][0]["likely_placeholder"] is False


def test_find_secrets_flags_a_truncated_documentation_example_as_likely_placeholder(tmp_path):
    # Found scanning a real repo's README during the real-repo validation
    # run: "..." is documentation's conventional way to mark elided content
    # (e.g. "99ae8af...snip...ec0f262ac"), and no real credential format
    # (base64, hex, JWT segments joined by single dots) ever contains a
    # run of 3+ literal dots.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text(
        'echo "export SESSION_SECRET=99ae8af...snip...ec0f262ac"\n'
    )

    result = find_secrets(repo)

    assert result["findings"][0]["pattern"] == "generic_credential_assignment"
    assert result["findings"][0]["likely_placeholder"] is True


def test_find_secrets_recognizes_githubs_own_published_openapi_example_values(tmp_path):
    # Found scanning a real repo vendoring GitHub's official OpenAPI spec
    # (github/rest-api-description) during the real-repo validation run:
    # its documented example App JSON uses these exact fixed values across
    # every repo that vendors it verbatim - high-entropy and non-repeating,
    # so neither the marker-word nor the repetition check catches them.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "openapi.yaml").write_text(
        "client_secret: 1726be1638095a19edd134c77bde3aa2ece1e5d8\n"
        "webhook_secret: e340154128314309424b7c8e90325147d99fdafa\n"
        "token: ghs_16C7e42F292c6912E7710c838347Ae178B4a\n"
    )

    result = find_secrets(repo)

    assert len(result["findings"]) == 3
    assert all(f["likely_placeholder"] is True for f in result["findings"])


def test_find_secrets_detects_unquoted_generic_credentials_and_multiple_matches(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text(
        "DB_PASSWORD=Tr0ub4dor4NoSpecialChars\n"
        "export API_KEY=abcdefghijklmnopqrstuvwx1234\n"
        "password: mysecretvalue1234567890\n"
        "old_key=AKIA1234567890ABCDEF new_key=AKIAABCDEFGHIJKLMNOP\n"
    )

    findings = find_secrets(repo)["findings"]

    assert sum(f["pattern"] == "generic_credential_assignment" for f in findings) == 3
    assert sum(f["pattern"] == "aws_access_key_id" for f in findings) == 2


def test_find_secrets_detects_credential_value_containing_a_dot(tmp_path):
    # Regression: newer Google AI Studio keys use a dotted shape
    # ("AQ.Ab8R...") rather than the older AIza-prefixed google_api_key
    # format - the generic value class didn't include ".", so the match
    # stopped after 2 characters, fell under the 16-char minimum, and the
    # whole credential went undetected rather than just unredacted.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text(
        "GEMINI_API_KEY=AQ.NotARealKey0123456789ABCDEFGHIJKLMNOPqrstuv\n"
    )

    findings = find_secrets(repo)["findings"]

    assert sum(f["pattern"] == "generic_credential_assignment" for f in findings) == 1


def test_find_secrets_detects_dotted_attribute_credential_assignment(tmp_path):
    # Regression: the left-boundary class allowed whitespace, "_", and "-"
    # before the keyword but not ".", so a dotted attribute assignment
    # (self.PASSWORD=..., cfg.API_KEY=...) - one of the most common
    # hardcoded-credential shapes in object-oriented code - was silently
    # invisible to this pattern. MYPASSWORD= (no separator at all) must
    # still not match.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text(
        "self.PASSWORD = 'Tr0ub4dor4NoSpecialChars'\n"
        "cfg.API_KEY = 'abcdefghijklmnopqrstuvwx1234'\n"
        "MYPASSWORD = 'shouldnotmatchatall1234567890'\n"
    )

    findings = find_secrets(repo)["findings"]

    assert sum(f["pattern"] == "generic_credential_assignment" for f in findings) == 2


def test_find_secrets_detects_token_and_secret_key_keywords(tmp_path):
    # Real bug found via audit: TOKEN wasn't in the keyword alternation at
    # all, so AUTH_TOKEN=/ACCESS_TOKEN=/API_TOKEN=/bare TOKEN= were all
    # silently invisible unless the value itself happened to match a
    # format-specific pattern (gh*_/xox*-), which an arbitrary opaque
    # token never will. SECRET_KEY= was invisible too, for a subtler
    # reason: "SECRET" is in the keyword list, but SECRET_KEY= has "_KEY="
    # right after "SECRET", not the separator, so the existing "SECRET"
    # alternative never matched at that position - SECRET_KEY is Django's
    # and Flask's own settings variable name, not a hypothetical shape.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.py").write_text(
        "SECRET_KEY = 'django-insecure-abc123def456ghi789jkl012mno345pqr'\n"
        "AUTH_TOKEN = 'abc123def456ghi789jkl012mno345pqrstuvwx'\n"
        "ACCESS_TOKEN = 'abc123def456ghi789jkl012mno345pqrstuvwx'\n"
        "TOKEN = 'abc123def456ghi789jkl012mno345pqrstuvwx'\n"
    )

    findings = find_secrets(repo)["findings"]

    assert sum(f["pattern"] == "generic_credential_assignment" for f in findings) == 4


def test_find_secrets_does_not_flag_a_bare_key_or_token_as_a_field_name(tmp_path):
    # A bare "KEY" keyword was deliberately not added alongside TOKEN/
    # SECRET_KEY above: PUBLIC_KEY="ssh-rsa ..." is a real, common shape
    # that is genuinely NOT a secret (public keys are meant to be public),
    # and would false-positive under a bare KEY keyword. Separately,
    # "TOKEN" only matches when it's immediately followed by the
    # keyword/separator boundary - a field NAME like
    # CSRF_TOKEN_FIELD_NAME= (TOKEN followed by "_FIELD_NAME", not "=")
    # must not match either.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.py").write_text(
        "PUBLIC_KEY = 'ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQC'\n"
        "CSRF_TOKEN_FIELD_NAME = 'csrfmiddlewaretoken1234567890'\n"
        "MAX_TOKEN_LENGTH = 4096\n"
    )

    findings = find_secrets(repo)["findings"]

    assert findings == []


def test_find_secrets_detects_quoted_key_credential_assignment(tmp_path):
    # Regression: neither the left-boundary class nor the post-keyword gap
    # before ':'/'=' accounted for the keyword's own closing quote, and the
    # right-boundary lookahead didn't include '}' or ']' - so a JSON/YAML/
    # dict-literal quoted-key credential ("API_KEY": "...", 'password': '...')
    # was completely invisible, whether or not it was the last key in the
    # object. This is the single most common real shape a hardcoded secret
    # takes in config files (docker-compose environment blocks, terraform
    # .tfvars, settings.json, a Python/JS dict literal) - not an edge case.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.json").write_text(
        '{"API_KEY": "sk-abcdefghijklmnopqrstuv"}\n'
        '{"password": "abcdefghijklmnopqrstuv", "x": 1}\n'
        "{'API_KEY': 'sk-abcdefghijklmnopqrstuv'}\n"
        '["API_KEY=sk-abcdefghijklmnopqrstuv"]\n'
    )

    findings = find_secrets(repo)["findings"]

    assert sum(f["pattern"] == "generic_credential_assignment" for f in findings) == 4


def test_find_secrets_detects_bracket_subscript_key_credential_assignment(tmp_path):
    # Regression: the quoted-key fix above covers a plain dict literal
    # ("API_KEY": "...") but left an equally common real shape uncovered -
    # bracket-subscript key assignment (os.environ["API_KEY"] = "...",
    # config["SECRET"] = "...", JS process.env['API_KEY'] = '...'). The
    # keyword's closing quote is followed by "]" before "=", which the
    # post-keyword gap couldn't skip over either. Confirmed as a real,
    # silent false negative by direct testing before this fix.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.py").write_text(
        'os.environ["API_KEY"] = "sk-abcdefghijklmnopqrstuv"\n'
        "config['SECRET'] = 'abcdefghijklmnopqrstuv'\n"
    )
    (repo / "config.js").write_text(
        "process.env['API_KEY'] = 'sk-abcdefghijklmnopqrstuv';\n"
    )

    findings = find_secrets(repo)["findings"]

    assert sum(f["pattern"] == "generic_credential_assignment" for f in findings) == 3


def test_find_secrets_detects_fine_grained_github_and_sts_aws_tokens(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "tokens.txt").write_text(
        "github_pat_1234567890abcdefghijkl\nASIA1234567890ABCDEF\n"
    )

    patterns = {finding["pattern"] for finding in find_secrets(repo)["findings"]}
    assert patterns == {"github_token", "aws_access_key_id"}


def test_find_secrets_detects_npm_and_pypi_publish_tokens(tmp_path):
    # The tokens are generated here rather than written out as literals: a
    # realistic-looking publish token in a repository is exactly what GitHub's
    # push protection and this scanner's own history scan exist to block, and
    # a fixed seed still keeps the test deterministic.
    # The helper reproduces the prefix every real token carries; the familiar
    # pypi-AgEIcHlwaS5vcmc is what it yields for pypi.org.
    assert _macaroon_header("pypi.org") == "AgEIcHlwaS5vcmc"
    rng = random.Random(1363)
    npm_token = "npm_" + _random_token(rng, 36)
    pypi_token = "pypi-" + _macaroon_header("pypi.org") + _random_token(rng, 110, _BASE64URL_ALPHABET)
    repo = tmp_path / "repo"
    repo.mkdir()
    # Neither line names the value: no TOKEN=/API_KEY= beside it, so only a
    # format-specific pattern can catch them (issue #1363's own repro).
    (repo / "publish.sh").write_text(f"x = {npm_token}\n")
    (repo / "index-url.txt").write_text(f"x = {pypi_token}\n")

    findings = find_secrets(repo)["findings"]

    assert sorted((finding["path"], finding["line"], finding["pattern"]) for finding in findings) == [
        ("index-url.txt", 1, "pypi_token"),
        ("publish.sh", 1, "npm_token"),
    ]
    # A real token is not a placeholder, and the generic assignment pattern
    # must not report the same value a second time under its own name.
    assert all(finding["likely_placeholder"] is False for finding in findings)


def test_find_secrets_detects_npm_and_pypi_tokens_inside_a_url(tmp_path):
    # Where these tokens actually leak: pasted into a registry URL or a shell
    # command, surrounded by punctuation rather than sitting alone on a line.
    rng = random.Random(42)
    npm_token = "npm_" + _random_token(rng, 36)
    pypi_token = "pypi-" + _macaroon_header("pypi.org") + _random_token(rng, 90, _BASE64URL_ALPHABET)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.md").write_text(
        f"registry={{\"_authToken\":\"{npm_token}\"}}\n"
        f"pip install --index-url https://__token__:{pypi_token}@upload.pypi.org/legacy/\n"
    )

    patterns = [finding["pattern"] for finding in find_secrets(repo)["findings"]]

    assert patterns == ["npm_token", "pypi_token"]


def test_find_secrets_detects_a_testpypi_publish_token(tmp_path):
    # TestPyPI tokens encode testpypi.org rather than pypi.org, so only the
    # "AgE" start is shared with a pypi.org token - a pattern anchored on the
    # longer pypi.org prefix misses every TestPyPI token.
    rng = random.Random(1358)
    token = "pypi-" + _macaroon_header("testpypi.org") + _random_token(rng, 100, _BASE64URL_ALPHABET)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "publish.sh").write_text(f"x = {token}\n")

    findings = find_secrets(repo)["findings"]

    assert [(finding["pattern"], finding["path"]) for finding in findings] == [("pypi_token", "publish.sh")]
    assert findings[0]["likely_placeholder"] is False


def test_find_secrets_ignores_npm_and_pypi_near_misses(tmp_path):
    # Shapes that only resemble a token: npm's own script/variable names, a
    # run one character short of npm's 36, a name that merely ends in "npm_",
    # the bare PyPI header, a documentation example truncated with "..." (which
    # leaves no base64url run), and an ordinary package name starting pypi-.
    rng = random.Random(7)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text(
        json.dumps({"scripts": {"npm_install": "npm ci", "npm_run_tests": "npm test"}}) + "\n"
    )
    (repo / "short.js").write_text(f"x = npm_{_random_token(rng, 35)}\n")
    (repo / "prefixed.js").write_text(f"x = mynpm_{_random_token(rng, 36)}\n")
    (repo / "names.md").write_text(
        "The header is pypi-AgEIcHlwaS5vcmc and the body varies.\n"
        "For example: pypi-AgEIcHlwaS5vcmc...\n"
        "Packages: pypi-simple-html-parser, pypi-json-api-client\n"
    )

    assert find_secrets(repo)["findings"] == []


def test_find_secrets_ignores_ignored_dirs_and_binary_extensions(tmp_path):
    repo = tmp_path / "repo"
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "secret.js").write_text('KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    (repo / "logo.png").write_bytes(b"AKIAABCDEFGHIJKLMNOP" + b"\x89PNG")
    (repo / "clean.py").write_text("x = 1\n")

    result = find_secrets(repo)

    assert result["findings"] == []
    assert result["scanned_files"] == 1


def test_find_secrets_scans_file_after_former_size_cap(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "huge.py").write_text("# " + ("x" * (10 * 1024 * 1024)) + '\nKEY = "AKIAABCDEFGHIJKLMNOP"\n')
    (repo / "small.py").write_text("x = 1\n")

    result = find_secrets(repo)

    assert result["scanned_files"] == 2
    assert any(item["path"] == "huge.py" for item in result["findings"])


def test_find_secrets_no_matches_in_ordinary_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("def add(a, b):\n    return a + b\n")

    result = find_secrets(repo)

    assert result["findings"] == []
    assert result["scanned_files"] == 1


def test_find_secrets_does_not_follow_a_symlinked_file_outside_the_repo(tmp_path):
    # Before this fix, a symlinked file was still is_file() == True and got
    # scanned/reported on even though it points outside the intended repo root.
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    symlink_or_skip(repo / "linked.py", tmp_path / "outside.py")

    result = find_secrets(repo)

    assert result["findings"] == []
    assert result["scanned_files"] == 0


def test_find_secrets_does_not_descend_into_a_symlinked_directory_outside_the_repo(tmp_path):
    # A symlinked directory isn't itself is_file(), so the first check alone
    # doesn't protect against it - Path.rglob("*") still recurses through a
    # symlinked directory's contents by default, scanning real files outside
    # the repo as if they were part of it.
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    symlink_or_skip(repo / "linked_dir", tmp_path / "outside")

    result = find_secrets(repo)

    assert result["findings"] == []
    assert result["scanned_files"] == 0


def test_find_secrets_generic_credential_preview_previews_the_value_not_the_keyword(tmp_path):
    # The property under test is unchanged: the preview must be derived from
    # the credential VALUE, not from the "secret"/"password"/"api_key" keyword
    # that happens to precede it on the line. It used to be checked by
    # asserting the preview began with the value's own first four characters,
    # which is no longer true (and was itself the leak). Checked here instead
    # by holding the keyword fixed and varying only the value: a preview keyed
    # off the keyword would be identical across both files.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text('secret = "totallyrealvalue1234567890tailend"\n')
    (repo / "b.py").write_text('secret = "adifferentvalue0987654321tailend"\n')

    previews = {f["path"]: f for f in find_secrets(repo)["findings"]}

    assert previews["a.py"]["pattern"] == "generic_credential_assignment"
    assert "totallyrealvalue1234567890tailend" not in previews["a.py"]["match_preview"]
    assert previews["a.py"]["match_preview"] != previews["b.py"]["match_preview"]
    assert not previews["a.py"]["match_preview"].lower().startswith("secr")


def test_find_secrets_always_includes_accepted_key_defaulting_false(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')

    result = find_secrets(repo)

    assert result["findings"][0]["accepted"] is False


def test_find_secrets_marks_a_baselined_finding_as_accepted(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    preview = find_secrets(repo)["findings"][0]["match_preview"]

    baseline = [{"path": "config.py", "pattern": "aws_access_key_id", "match_preview": preview}]
    result = find_secrets(repo, baseline=baseline)

    assert result["findings"][0]["accepted"] is True


def test_find_secrets_baseline_does_not_accept_a_non_matching_finding(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')

    baseline = [{"path": "other.py", "pattern": "aws_access_key_id", "match_preview": "AKIA****...MNOP"}]
    result = find_secrets(repo, baseline=baseline)

    assert result["findings"][0]["accepted"] is False


def test_load_secrets_baseline_reads_a_valid_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    entry = {"path": "config.py", "pattern": "aws_access_key_id", "match_preview": "AKIA****...MNOP"}
    (repo / ".aletheore.json").write_text(json.dumps({"accepted_secrets": [entry]}))

    assert load_secrets_baseline(repo) == [entry]


def test_load_secrets_baseline_returns_empty_list_when_file_missing(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    assert load_secrets_baseline(repo) == []


def test_load_secrets_baseline_returns_empty_list_on_malformed_json(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".aletheore.json").write_text("{not valid json")

    assert load_secrets_baseline(repo) == []


def test_load_secrets_baseline_returns_empty_list_when_key_is_not_a_list(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".aletheore.json").write_text(json.dumps({"accepted_secrets": "not-a-list"}))

    assert load_secrets_baseline(repo) == []


def test_load_secrets_baseline_filters_out_non_dict_entries(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    entry = {"path": "config.py", "pattern": "aws_access_key_id", "match_preview": "AKIA****...MNOP"}
    (repo / ".aletheore.json").write_text(json.dumps({"accepted_secrets": [entry, "garbage", 5]}))

    assert load_secrets_baseline(repo) == [entry]


def test_match_preview_no_longer_leaks_characters_of_the_value(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')

    findings = find_secrets(repo)["findings"]

    assert findings, "expected the planted secret to be detected"
    preview = findings[0]["match_preview"]
    assert preview.startswith("sha256:")
    # The specific regression: the old format emitted the first four and last
    # four real characters, so these must not survive anywhere in the preview.
    assert "AKIA" not in preview
    assert "MNOP" not in preview


def test_match_preview_is_salted_so_the_same_value_differs_by_location(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    secret = 'AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n'
    (repo / "a.py").write_text(secret)
    (repo / "b.py").write_text(secret)

    previews = {f["path"]: f["match_preview"] for f in find_secrets(repo)["findings"]}

    assert len(previews) == 2
    assert previews["a.py"] != previews["b.py"]


def test_match_preview_is_stable_across_scans_of_the_same_file(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')

    first = find_secrets(repo)["findings"][0]["match_preview"]
    second = find_secrets(repo)["findings"][0]["match_preview"]

    assert first == second, "baseline matching depends on this being deterministic"


def test_a_baseline_written_in_the_old_preview_format_still_matches(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    value = "AKIAABCDEFGHIJKLMNOP"
    (repo / "app.py").write_text(f'AWS_KEY = "{value}"\n')
    detected = find_secrets(repo)["findings"][0]
    legacy_baseline = [
        {
            "path": "app.py",
            "pattern": detected["pattern"],
            "match_preview": f"{value[:4]}{'*' * 4}...{value[-4:]}",
        }
    ]

    findings = find_secrets(repo, baseline=legacy_baseline)["findings"]

    assert findings[0]["accepted"] is True


def test_a_baseline_written_in_the_new_preview_format_matches(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    detected = find_secrets(repo)["findings"][0]
    baseline = [
        {"path": "app.py", "pattern": detected["pattern"], "match_preview": detected["match_preview"]}
    ]

    findings = find_secrets(repo, baseline=baseline)["findings"]

    assert findings[0]["accepted"] is True


def test_find_secrets_does_not_mark_random_long_decimal_token_as_placeholder(tmp_path):
    # Pure-digit values compress to zlib's floor sooner than hex (10 vs 16
    # symbols), so the hex cap of 36 mislabeled random 31-36 digit credentials
    # as placeholders (96.8% at 36) and every consumer silently dropped them.
    import random

    rng = random.Random(7)
    repo = tmp_path / "repo"
    repo.mkdir()
    for i, length in enumerate((32, 34, 36)):
        token = "".join(rng.choice("0123456789") for _ in range(length))
        (repo / f"config{i}.py").write_text(f'API_TOKEN = "{token}"\n')

    result = find_secrets(repo)

    assert len(result["findings"]) == 3
    assert all(f["likely_placeholder"] is False for f in result["findings"])


def test_find_secrets_parallel_and_sequential_paths_give_identical_output(tmp_path, monkeypatch):
    import aletheore.scanner.graph as graph

    for i in range(8):
        (tmp_path / f"cfg{i}.py").write_text(
            f'AWS_KEY = "AKIA{"ABCDEFGHIJKLMNO" + str(i % 10)}"\nname = "service-{i}"\n'
        )
    monkeypatch.setattr(graph, "PARALLEL_PARSE_MIN_FILES", 10**9)
    sequential = find_secrets(tmp_path)
    monkeypatch.setattr(graph, "PARALLEL_PARSE_MIN_FILES", 1)
    monkeypatch.setenv("ALETHEORE_PARALLEL_PARSE_JOBS", "2")
    parallel = find_secrets(tmp_path)
    assert parallel == sequential
    assert sequential["scanned_files"] == 8 and len(sequential["findings"]) == 8


def _fake_pool_factory(plan, workers_seen, items_seen):
    """A stand-in for ProcessPoolExecutor. plan[i] is how many items the i-th pool
    yields before raising BrokenProcessPool (None means it completes). Raising
    from inside the map() generator mirrors the real thing: results yielded
    before the worker died are already in the caller's list."""
    from concurrent.futures.process import BrokenProcessPool

    plan = list(plan)

    class _FakePool:
        def __init__(self, max_workers=None, **kwargs):
            workers_seen.append(max_workers)
            self._limit = plan.pop(0) if plan else None

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def map(self, fn, items, **kwargs):
            items = list(items)
            items_seen.append(len(items))
            for index, item in enumerate(items):
                if self._limit is not None and index >= self._limit:
                    raise BrokenProcessPool("simulated dead worker")
                yield fn(item)

    return _FakePool


def test_scan_many_for_secrets_recovers_real_results_when_a_worker_dies(monkeypatch):
    import aletheore.scanner.graph as graph

    monkeypatch.setattr(graph, "PARALLEL_PARSE_MIN_FILES", 0)
    monkeypatch.setattr(graph, "_available_parallelism", lambda: 4)
    monkeypatch.setattr(secrets_module, "_scan_file_for_secrets", lambda job: [{"path": job[1]}])
    workers, seen = [], []
    monkeypatch.setattr(graph, "ProcessPoolExecutor", _fake_pool_factory([1, None], workers, seen))

    from pathlib import Path

    results = secrets_module._scan_many_for_secrets([(Path(n), n) for n in ("a.py", "b.py", "c.py")])

    assert results == [[{"path": "a.py"}], [{"path": "b.py"}], [{"path": "c.py"}]]


def test_scan_many_for_secrets_fails_instead_of_reporting_unscanned_files_clean(monkeypatch):
    # A file whose worker keeps dying was never scanned. Reporting it as "no
    # findings" would be a false green, and because this stage is cached per
    # file it would be stored as clean too.
    import pytest
    from concurrent.futures.process import BrokenProcessPool
    import aletheore.scanner.graph as graph

    monkeypatch.setattr(graph, "PARALLEL_PARSE_MIN_FILES", 0)
    monkeypatch.setattr(graph, "_available_parallelism", lambda: 2)
    monkeypatch.setattr(secrets_module, "_scan_file_for_secrets", lambda job: [{"path": job[1]}])
    monkeypatch.setattr(graph, "ProcessPoolExecutor", _fake_pool_factory([1, 0, 0], [], []))

    from pathlib import Path

    with pytest.raises(BrokenProcessPool, match="2 of 3 files were not scanned"):
        secrets_module._scan_many_for_secrets([(Path(n), n) for n in ("a.py", "b.py", "c.py")])


def test_a_failed_secrets_scan_does_not_cache_the_unscanned_file_as_clean(tmp_path, monkeypatch):
    # The regression that matters: after a scan aborts because workers died, the
    # next normal scan must still find the secret. Nothing may have been written
    # to the per-file cache for a file that was never scanned.
    import pytest
    from concurrent.futures.process import BrokenProcessPool
    import aletheore.scanner.graph as graph

    repo = tmp_path / "repo"
    repo.mkdir()
    # The per-file cache only exists once a previous scan created .aletheore/,
    # i.e. on a re-scan. Without this the test would never touch the cache.
    (repo / ".aletheore").mkdir()
    (repo / "config.py").write_text('AWS_KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    monkeypatch.delenv("ALETHEORE_DISABLE_LOCAL_SCAN_CACHE", raising=False)
    monkeypatch.delenv("ALETHEORE_FILE_CACHE_PATH", raising=False)

    with monkeypatch.context() as broken:
        broken.setattr(graph, "PARALLEL_PARSE_MIN_FILES", 0)
        broken.setattr(graph, "_available_parallelism", lambda: 2)
        broken.setattr(graph, "ProcessPoolExecutor", _fake_pool_factory([0, 0, 0], [], []))
        with pytest.raises(BrokenProcessPool):
            find_secrets(repo)

    result = find_secrets(repo)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["path"] == "config.py"
    assert (tmp_path / "repo" / ".aletheore" / "file-cache.db").exists()  # the cache really was in play


_ONE_LINE_KEY_BODY = "MIIBogIBAAJBAMYyESZLdNb8DPh2SXP0h9E5cLXCwd6P8XkYzWuJZR3kV0Cw6R7X"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        # A Google service-account file, and a key in an .env file: the whole key is on the header's own line.
        (
            "service-account.json",
            json.dumps({"private_key": f"-----BEGIN PRIVATE KEY-----\n{_ONE_LINE_KEY_BODY}\n-----END PRIVATE KEY-----\n"}, indent=2),
        ),
        ("prod.env", f'JWT_KEY="-----BEGIN RSA PRIVATE KEY-----\\n{_ONE_LINE_KEY_BODY}\\n-----END RSA PRIVATE KEY-----"\nPORT=80\n'),
    ],
)
def test_find_secrets_keeps_a_private_key_stored_on_one_line(tmp_path, name, text):
    (tmp_path / name).write_text(text)

    findings = [f for f in find_secrets(tmp_path)["findings"] if f["pattern"] == "private_key_header"]

    assert [f["likely_placeholder"] for f in findings] == [False]


def test_find_secrets_judges_each_one_line_key_by_the_text_after_its_own_header(tmp_path):
    certificate = f"-----BEGIN CERTIFICATE-----\\n{_ONE_LINE_KEY_BODY}\\n-----END CERTIFICATE-----"
    empty_key = "-----BEGIN PRIVATE KEY-----\\n-----END PRIVATE KEY-----"
    real_key = f"-----BEGIN PRIVATE KEY-----\\n{_ONE_LINE_KEY_BODY}\\n-----END PRIVATE KEY-----"
    (tmp_path / "a.json").write_text(f'{{"cert": "{certificate}", "key": "{empty_key}"}}\n')
    (tmp_path / "b.json").write_text(f'{{"example": "{empty_key}", "pad": "{"x " * 150}", "key": "{real_key}"}}\n')

    placeholders = {
        path: [f["likely_placeholder"] for f in find_secrets(tmp_path)["findings"] if f["path"] == path and f["pattern"] == "private_key_header"]
        for path in ("a.json", "b.json")
    }

    assert placeholders == {"a.json": [True], "b.json": [True, False]}


def test_find_secrets_still_flags_one_line_header_and_footer_with_no_key_between(tmp_path):
    (tmp_path / "pem.py").write_text('return "-----BEGIN PRIVATE KEY-----\\n" + body + "\\n-----END PRIVATE KEY-----\\n"\n')

    findings = find_secrets(tmp_path)["findings"]

    assert [f["likely_placeholder"] for f in findings] == [True]


def test_find_secrets_ignores_unrelated_text_far_along_a_minified_line(tmp_path):
    # A bundled PEM library: the header is a string constant, and the rest of the file is on the same line.
    (tmp_path / "bundle.js").write_text(
        'a="-----BEGIN PRIVATE KEY-----"+n;' + "b(c);" * 60 + f'd="{_ONE_LINE_KEY_BODY}";\n'
    )

    assert [f["likely_placeholder"] for f in find_secrets(tmp_path)["findings"]] == [True]


def test_text_after_an_empty_key_on_one_line_is_not_its_body():
    from aletheore.secrets import _private_key_header_has_no_body

    header = "-----BEGIN PRIVATE KEY-----"
    line = '{"key": "' + header + '\\n-----END PRIVATE KEY-----", "checksum": "0123456789abcdef0123456789abcdef"}'
    assert _private_key_header_has_no_body([line], 1, line.index(header) + len(header))



def test_letters_only_vault_token_is_not_a_placeholder():
    # Built at runtime so no token-shaped literal is committed.
    token = "".join(("hv", "s.")) + string.ascii_letters[:24]
    assert not _is_likely_placeholder("app/settings.py", token, "vault_token")


def test_dotted_identifier_is_still_a_placeholder_for_other_patterns():
    assert _is_likely_placeholder("app/settings.py", "settings.api_secret", "generic_credential_assignment")
