"""Vendor token patterns whose length is a range or that have more than one shape.

The fixed-length ones are rows in test_secrets.py's parametrized near-miss test;
"drop the last character" is not a near miss for a rule that accepts 32 to 64
characters, so these spell out valid and invalid values instead. Every value is
assembled at runtime so no token-shaped literal is committed.
"""

import random
import string

import pytest

from aletheore.secrets import find_secrets

_ALNUM = string.ascii_letters + string.digits
_HEX = string.hexdigits[:16]
_URL = _ALNUM + "-_"
_B64 = _ALNUM + "+/"
_UPPER_DIGITS = string.ascii_uppercase + string.digits


def _r(rng: random.Random, n: int, alphabet: str) -> str:
    return "".join(rng.choice(alphabet) for _ in range(n))


def _cases(rng: random.Random) -> dict[str, tuple[list[str], list[str]]]:
    """pattern name -> (values that must be found, values that must not)."""
    return {
        "notion_token": (
            ["".join(("nt", "n_")) + _r(rng, 11, string.digits) + _r(rng, 35, _ALNUM)],
            [
                "".join(("nt", "n_")) + _r(rng, 11, string.digits) + _r(rng, 34, _ALNUM),
                "".join(("nt", "n_")) + _r(rng, 10, string.digits) + "x" + _r(rng, 35, _ALNUM),
            ],
        ),
        "sentry_token": (
            [
                "".join(("sntr", "yu_")) + _r(rng, 64, _HEX),
                "".join(("sntr", "ys_eyJ")) + _r(rng, 120, _B64) + "_" + _r(rng, 43, _B64),
                "".join(("sntr", "ys_eyJ")) + _r(rng, 119, _B64) + "==_" + _r(rng, 43, _B64),
            ],
            [
                "".join(("sntr", "yu_")) + _r(rng, 63, _HEX),
                "".join(("sntr", "yu_")) + _r(rng, 65, _HEX),
                # the payload without its signature, and a signature one character short or long
                "".join(("sntr", "ys_eyJ")) + _r(rng, 120, _B64),
                "".join(("sntr", "ys_eyJ")) + _r(rng, 120, _B64) + "_" + _r(rng, 42, _B64),
                "".join(("sntr", "ys_eyJ")) + _r(rng, 120, _B64) + "_" + _r(rng, 44, _B64),
            ],
        ),
        "planetscale_token": (
            [
                "".join(("psc", "ale_tkn_")) + _r(rng, 32, _ALNUM),
                "".join(("psc", "ale_pw_")) + _r(rng, 64, _ALNUM),
                "".join(("psc", "ale_oauth_")) + _r(rng, 40, _URL),
            ],
            [
                "".join(("psc", "ale_tkn_")) + _r(rng, 31, _ALNUM),
                "".join(("psc", "ale_tkn_")) + _r(rng, 65, _ALNUM),
                "".join(("psc", "ale_other_")) + _r(rng, 40, _ALNUM),
            ],
        ),
        "slack_webhook_url": (
            [
                "https://hooks.slack.com/services/T" + _r(rng, 8, _UPPER_DIGITS) + "/B" + _r(rng, 10, _UPPER_DIGITS)
                + "/" + _r(rng, 24, _ALNUM),
                "https://hooks.slack.com/workflows/T" + _r(rng, 10, _UPPER_DIGITS) + "/A" + _r(rng, 10, _UPPER_DIGITS)
                + "/" + _r(rng, 18, string.digits) + "/" + _r(rng, 24, _ALNUM),
                "https://hooks.slack.com/triggers/T" + _r(rng, 10, _UPPER_DIGITS) + "/" + _r(rng, 13, string.digits)
                + "/" + _r(rng, 32, _HEX),
            ],
            [
                "https://hooks.slack.com/services/T" + _r(rng, 8, _UPPER_DIGITS) + "/B" + _r(rng, 10, _UPPER_DIGITS)
                + "/" + _r(rng, 5, _ALNUM),
                "https://example.com/services/T" + _r(rng, 8, _UPPER_DIGITS) + "/B" + _r(rng, 10, _UPPER_DIGITS)
                + "/" + _r(rng, 24, _ALNUM),
            ],
        ),
        "slack_app_token": (
            ["".join(("xa", "pp-1-A")) + _r(rng, 10, _UPPER_DIGITS) + "-" + _r(rng, 12, string.digits) + "-"
             + _r(rng, 40, string.ascii_lowercase + string.digits)],
            ["".join(("xa", "pp-")) + _r(rng, 10, string.ascii_lowercase)],
        ),
        "vault_token": (
            ["".join(("hv", "s.")) + _r(rng, 90, _URL), "".join(("hv", "s.")) + _r(rng, 120, _URL),
             "".join(("hv", "b.")) + _r(rng, 138, _URL)],
            ["".join(("hv", "s.")) + _r(rng, 89, _URL), "".join(("hv", "s.")) + _r(rng, 121, _URL),
             "".join(("hv", "b.")) + _r(rng, 137, _URL)],
        ),
        "terraform_cloud_token": (
            [_r(rng, 14, _ALNUM) + ".atlasv1." + _r(rng, 60, _URL), _r(rng, 14, _ALNUM) + ".atlasv1." + _r(rng, 70, _URL)],
            [_r(rng, 14, _ALNUM) + ".atlasv1." + _r(rng, 59, _URL), _r(rng, 13, _ALNUM) + ".atlasv1." + _r(rng, 64, _URL)],
        ),
        "gitlab_token_extra": (
            [
                "".join(("glc", "bt-")) + _r(rng, 3, _ALNUM) + "_" + _r(rng, 20, _URL),
                "".join(("glf", "fct-")) + _r(rng, 20, _URL),
                "".join(("gli", "mt-")) + _r(rng, 25, _URL),
                "".join(("gla", "gent-")) + _r(rng, 50, _URL),
                "".join(("glo", "as-")) + _r(rng, 64, _URL),
                "".join(("glp", "tt-")) + _r(rng, 40, _HEX),
                "".join(("gls", "oat-")) + _r(rng, 20, _URL),
                "".join(("GR13", "48941")) + _r(rng, 20, _URL),
            ],
            [
                "".join(("glf", "fct-")) + _r(rng, 19, _URL),
                "".join(("glp", "tt-")) + _r(rng, 40, "xyz"),
                "".join(("glc", "bt-")) + _r(rng, 8, _ALNUM) + "_" + _r(rng, 20, _URL),
            ],
        ),
        "stripe_restricted_key": (
            ["".join(("r", "k_live_")) + _r(rng, 24, _ALNUM), "".join(("r", "k_test_")) + _r(rng, 10, _ALNUM)],
            ["".join(("r", "k_live_")) + _r(rng, 9, _ALNUM), "".join(("r", "k_other_")) + _r(rng, 24, _ALNUM)],
        ),
        "newrelic_key": (
            ["".join(("NR", "II-")) + _r(rng, 32, _ALNUM), "".join(("NR", "JS-")) + _r(rng, 19, _HEX)],
            ["".join(("NR", "II-")) + _r(rng, 31, _ALNUM), "".join(("NR", "JS-")) + _r(rng, 19, "xyz")],
        ),
        "flyio_token": (
            ["".join(("fm", "2_")) + _r(rng, 120, _B64), "".join(("fm", "1r_")) + _r(rng, 100, _B64) + "=="],
            ["".join(("fm", "2_")) + _r(rng, 99, _B64), "".join(("fm", "3_")) + _r(rng, 120, _B64)],
        ),
        "bedrock_api_key": (
            ["".join(("AB", "SK")) + _r(rng, 109, _B64), "".join(("AB", "SK")) + _r(rng, 269, _B64)],
            ["".join(("AB", "SK")) + _r(rng, 108, _B64)],
        ),
    }


@pytest.mark.parametrize("name", sorted(_cases(random.Random(0))))
def test_vendor_token_valid_and_invalid_shapes(tmp_path, name):
    rng = random.Random(1234)
    valid, invalid = _cases(rng)[name]
    repo = tmp_path / "repo"
    repo.mkdir()
    lines = [f"x = {value}" for value in valid]
    lines += [f"x = {value}" for value in invalid]
    # A wrapped-in-prefix variant of every valid value must not match either. A
    # URL is self-delimiting (a name before "https://" does not change it), so
    # it is left out of this check.
    lines += [f"x = my_{value}" for value in valid if not value.startswith("http")]
    (repo / "config.txt").write_text("\n".join(lines) + "\n")

    findings = find_secrets(repo)["findings"]

    assert [(f["line"], f["pattern"]) for f in findings] == [(i, name) for i in range(1, len(valid) + 1)]
    assert all(value not in f["match_preview"] for f in findings for value in valid)


# The vendor patterns that are rows of test_secrets.py's parametrized near-miss test.
_FIXED_LENGTH_ROWS = {
    "databricks_token", "rubygems_token", "pulumi_token", "readme_token", "prefect_token", "shippo_token",
    "scalingo_token", "brevo_token", "perplexity_key", "heroku_key_v2", "age_secret_key", "alibaba_access_key_id",
    "dynatrace_token", "doppler_token", "clojars_token", "cloudflare_origin_ca_key", "atlassian_token",
    "artifactory_key", "newrelic_key", "digitalocean_oauth_token",
}


def test_every_vendor_pattern_is_found_through_find_secrets_by_some_test():
    """Vendor patterns only run on a line that contains one of _VENDOR_PREFIXES. A
    pattern whose prefix is missing from that list would never fire, and the only
    thing that notices is a test that finds it through find_secrets. So every
    vendor pattern must be named by one."""
    from aletheore.secrets import _VENDOR_PATTERN_NAMES

    covered = _FIXED_LENGTH_ROWS | set(_cases(random.Random(0)))
    assert covered == set(_VENDOR_PATTERN_NAMES)


def test_slack_webhook_in_url_context_is_found_and_not_a_placeholder(tmp_path):
    rng = random.Random(7)
    value = ("https://hooks.slack.com/services/T" + _r(rng, 8, _UPPER_DIGITS) + "/B" + _r(rng, 10, _UPPER_DIGITS)
             + "/" + _r(rng, 24, _ALNUM))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "deploy.sh").write_text(f"curl -X POST -d @msg.json {value}\n")

    findings = find_secrets(repo)["findings"]

    assert [(f["pattern"], f["likely_placeholder"]) for f in findings] == [("slack_webhook_url", False)]


def test_a_short_vault_root_token_is_found(tmp_path):
    from aletheore.secrets import find_secrets

    token = "hvs." + "Qm7xK2pLw9VbN4tRz8YcH3sD"
    (tmp_path / "login.sh").write_text(f"vault login {token}\n", encoding="utf-8")
    assert [f["pattern"] for f in find_secrets(tmp_path)["findings"]] == ["vault_token"]
