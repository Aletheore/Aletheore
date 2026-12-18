import re
import shutil
import subprocess
import inspect

import pytest

from app_server import frontend

# Every dashboard page is a Python string constant with an embedded <script>
# block, built out of ordinary '...' + '...' JavaScript string concatenation
# - which means an apostrophe inside that JS text (a contraction, a
# possessive) needs escaping at the JS level, not the Python one, since
# these constants are plain triple-quoted Python strings, not raw strings.
# Get that escaping wrong (one backslash instead of two, or vice versa) and
# Python happily accepts it - the bug only shows up as broken JavaScript in
# a real browser. Real bug, caught this way once already: see the commit
# that added this test.
_SCRIPT_BLOCK = re.compile(r"<script>(.*?)</script>", re.DOTALL | re.IGNORECASE)

_PAGE_CONSTANTS = [
    name
    for name in dir(frontend)
    if name.endswith("_HTML") and isinstance(getattr(frontend, name), str)
]

# _settings_html(), _overview_html(), and _picker_html() are built as
# zero-argument, lru_cache'd functions instead of module-level constants
# (each defers get_settings() to the first real request rather than
# Python import time - see each one's own docstring), so none of them
# matches the isinstance(..., str) filter above and all three would
# otherwise silently fall out of this test's coverage entirely. Named
# explicitly so their <script> blocks (including buyCredit()) keep
# getting the same JS syntax check as every other dashboard page.
_PAGE_CONSTANTS = _PAGE_CONSTANTS + ["_settings_html", "_overview_html", "_picker_html", "_usage_html"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available in this environment")
@pytest.mark.parametrize("page_constant", _PAGE_CONSTANTS)
def test_embedded_script_blocks_are_valid_javascript(page_constant, tmp_path):
    page = getattr(frontend, page_constant)
    html = page() if callable(page) else page
    scripts = _SCRIPT_BLOCK.findall(html)
    if not scripts:
        pytest.skip(f"{page_constant} has no <script> block")

    for i, script in enumerate(scripts):
        js_file = tmp_path / f"{page_constant}_{i}.js"
        js_file.write_text(script)
        result = subprocess.run(
            ["node", "--check", str(js_file)], capture_output=True, text=True
        )
        assert result.returncode == 0, (
            f"{page_constant}'s script block {i} is not valid JavaScript:\n{result.stderr}"
        )


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available in this environment")
def test_credits_page_script_is_valid_javascript(tmp_path):
    # Built by a function of the installation id, so it is not picked up by the
    # *_HTML constant sweep above.
    html = frontend._credits_page(123)
    for i, script in enumerate(_SCRIPT_BLOCK.findall(html)):
        js_file = tmp_path / f"credits_{i}.js"
        js_file.write_text(script)
        result = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        assert result.returncode == 0, f"credits page script block {i} is not valid JavaScript:\n{result.stderr}"


def test_wiki_markdown_escapes_before_promoting_tags():
    """AIRview file pages are model-written from repository content, so the
    renderer must escape first and only then promote markdown. If those steps
    were ever reordered, a repo could smuggle live HTML into the dashboard
    through the model's output."""
    js = frontend.FETCH_HELPERS
    body = js[js.index("function renderWikiMarkdown") :]
    body = body[: body.index("\nfunction ", 1)] if "\nfunction " in body[1:] else body
    escape_at = body.index("escapeHtml(String(src")
    promote_at = body.index("wiki-md-h")
    assert escape_at < promote_at, "markdown promoted before escaping"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_wiki_markdown_renders_untrusted_html_inert():
    js = frontend.FETCH_HELPERS
    start = js.index("function renderWikiMarkdown")
    end = js.index("\n}", js.index("return out.join")) + 2
    harness = (
        js[start:end]
        + "\nfunction escapeHtml(s){return String(s).replace(/[&<>\"']/g,"
        "function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"
        "\"'\":'&#39;'}[c];});}\n"
        "const out = renderWikiMarkdown('## H\\n<img src=x onerror=alert(1)>');\n"
        "if (/<img/i.test(out)) { throw new Error('live HTML survived: ' + out); }\n"
        "if (!out.includes('&lt;img')) { throw new Error('not escaped: ' + out); }\n"
        "if (!out.includes('wiki-md-h')) { throw new Error('heading not promoted'); }\n"
    )
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_wiki_banner_does_not_claim_a_separate_fast_model_for_incremental_updates():
    """model_tiers.resolve_model() has routed both the full AIRview build and
    every incremental update to the same model (Luna, whenever OPENAI_API_KEY
    is configured) since the 2026-08-09 routing change - see
    scan_worker/model_tiers.py's module docstring. The banner used to promise
    a cheap/fast model for updates, which stopped being true that day."""
    assert "kept current by a fast one" not in frontend.WIKI_HTML
    assert "frontier model" in frontend.WIKI_HTML


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_finding_action_button_escapes_line_not_just_path():
    # Regression test for a real bug (2026-10-12 Strix security review):
    # f.path was passed through escapeHtml() but f.line was concatenated
    # raw into an HTML attribute (data-line="..."). Findings are expected
    # to always carry a real integer line number by the time they reach
    # the dashboard, but that enforcement lives in src/aletheore (outside
    # this file), so this test does not rely on it - it proves the
    # rendering layer itself is safe regardless of what upstream
    # guarantees, by feeding a line value shaped like an attribute
    # breakout and confirming it can't inject a new attribute.
    js = frontend.SECURITY_HTML
    fn = _extract_js_function(js, "findingActionButtonHtml")
    harness = (
        "function escapeHtml(s){return String(s).replace(/[&<>\"']/g,"
        "function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"
        "\"'\":'&#39;'}[c];});}\n"
        + fn
        + "\n"
        "const malicious = {path: 'a.py', line: '1\" onmouseover=\"alert(1)\"', tool: 't', rule_id: 'r', content_fingerprint: ''};\n"
        "const out = findingActionButtonHtml('static_analysis', malicious, 'Fix', 'applyFix');\n"
        # A real, un-neutralized attribute injection would make the string
        # "onmouseover" appear as a literal new HTML attribute, i.e.
        # preceded by a real '"' and whitespace with no '&quot;' in between.
        "if (/\"\\s+onmouseover=\"/.test(out)) {\n"
        "  throw new Error('line value broke out of its attribute: ' + out);\n"
        "}\n"
        "if (!out.includes('&quot; onmouseover=&quot;alert(1)&quot;')) {\n"
        "  throw new Error('line value was not escaped at all: ' + out);\n"
        "}\n"
    )
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def _extract_js_function(source, name):
    # Balanced-brace extraction, not just js.index("\n}", ...) (that only
    # works for a function with no nested {} blocks of its own) - buySeat/
    # removeSeat/generateToken all have if/else and object-literal braces
    # nested inside them.
    marker = f"function {name}("
    start = source.index(marker)
    if source[max(0, start - 6) : start] == "async ":
        start -= 6
    open_brace = source.index("{", start)
    depth = 0
    for i in range(open_brace, len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start : i + 1]
    raise AssertionError(f"unbalanced braces extracting {name}")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize(
    "name,path,method",
    [
        ("buySeat", "/seats/buy", "POST"),
        ("removeSeat", "/seats/remove", "POST"),
    ],
)
def test_seat_billing_button_disabled_for_the_whole_request_and_reenabled_on_failure(name, path, method):
    # Real gap found via audit: buySeat/removeSeat had no double-click
    # guard at all - a second click landing before the first response came
    # back fired a second, genuinely separate POST to a real-money billing
    # endpoint. The backend's per-installation lock only serializes two
    # such requests against each other, it does not collapse them into
    # one purchase, so a customer double-clicking "Buy extra seat" could
    # be billed for two seats from what looked like one click. This
    # actually executes the extracted function under node (not just a
    # string search for "disabled = true" somewhere in the file) against a
    # controllable fake fetch, proving both that the button is disabled
    # BEFORE the network call resolves (the only time window a double-click
    # actually matters) and that a failed request re-enables it rather than
    # leaving the button permanently stuck.
    js = frontend._settings_html()
    # buySeat/removeSeat now call _newIdempotencyKey (real audit finding:
    # server-side idempotency guard for seat buy/remove) - must be defined
    # in this standalone harness too, or calling it throws ReferenceError.
    fn = _extract_js_function(js, "_newIdempotencyKey") + "\n" + _extract_js_function(js, name)
    harness = (
        fn
        + f"""
const calls = [];
const btn = {{ disabled: false }};
const status = {{ textContent: '', style: {{}} }};
const adminBase = '';
function loadSettings() {{ calls.push('loadSettings'); }}
global.document = {{ getElementById: function (id) {{ return status; }} }};
global.fetch = function (url, opts) {{
  calls.push([url, (opts || {{}}).method]);
  return Promise.resolve({{ ok: false, json: function () {{ return Promise.resolve({{ detail: 'nope' }}); }} }});
}};

const p = {name}(btn);
// Synchronous up to the first await - btn.disabled must already be true
// here, before the fetch promise has had any chance to settle.
if (btn.disabled !== true) {{ throw new Error('button not disabled before the network call'); }}

p.then(function () {{
  if (btn.disabled !== false) {{ throw new Error('button left disabled after a failed request'); }}
  if (calls.length !== 1) {{ throw new Error('expected exactly one fetch call, got ' + JSON.stringify(calls)); }}
  if (calls[0][0] !== adminBase + '{path}') {{ throw new Error('wrong URL: ' + calls[0][0]); }}
  if (calls[0][1] !== '{method}') {{ throw new Error('wrong method: ' + calls[0][1]); }}
  if (calls.indexOf('loadSettings') !== -1) {{ throw new Error('loadSettings should not run on failure'); }}
}}).catch(function (e) {{ console.error(e); process.exitCode = 1; }});
"""
    )
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("name", ["buySeat", "removeSeat"])
def test_seat_billing_button_reenables_after_a_network_failure_not_just_an_http_error(name):
    # Real gap found by Flash Review on the double-click-guard change
    # itself (#741): re-enabling only on the explicit else (HTTP error)
    # branch and the success path left the button stuck disabled forever
    # if fetch() itself REJECTED (network drop, timeout, DNS failure) -
    # the function exits via an unhandled promise rejection before res/data
    # ever exist, and no code path was left to run btn.disabled = false.
    # For a real-money action, that's a permanently stuck button with no
    # recovery short of a full page reload. try/finally must re-enable on
    # every exit, not just the two branches reachable when fetch() itself
    # succeeds.
    js = frontend._settings_html()
    # See the other seat-billing test's comment - _newIdempotencyKey must
    # be defined in this standalone harness too.
    fn = _extract_js_function(js, "_newIdempotencyKey") + "\n" + _extract_js_function(js, name)
    harness = (
        fn
        + f"""
const status = {{ textContent: '', style: {{}} }};
const adminBase = '';
global.document = {{ getElementById: function (id) {{ return status; }} }};
function loadSettings() {{ throw new Error('loadSettings must not run on a network failure'); }}
global.fetch = function (url, opts) {{
  return Promise.reject(new Error('network error'));
}};

const btn = {{ disabled: false }};
const p = {name}(btn);
if (btn.disabled !== true) {{ throw new Error('button not disabled before the network call'); }}

p.then(function () {{
  throw new Error('promise should have rejected, not resolved');
}}, function (err) {{
  if (btn.disabled !== false) {{ throw new Error('button left disabled after a rejected fetch'); }}
}}).catch(function (e) {{ console.error(e); process.exitCode = 1; }});
"""
    )
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_generate_token_button_disabled_for_the_whole_request_and_reenabled_on_failure():
    # Same real gap and fix as buySeat/removeSeat, in the "API tokens"
    # settings block (generateToken) - lower stakes (no money changes
    # hands), but the same double-click-fires-twice shape, fixed the same
    # way for consistency with every other button-triggered action on this
    # page.
    js = frontend._settings_html()
    fn = _extract_js_function(js, "generateToken")
    harness = (
        fn
        + """
const calls = [];
const btn = { disabled: false };
const input = { value: 'CI pipeline', focus: function () {} };
const out = { innerHTML: '' };
const adminBase = '';
function escapeHtml(s) { return s; }
function refreshTokenList() { calls.push('refreshTokenList'); }
global.document = {
  getElementById: function (id) { return id === 'new-token-label' ? input : out; },
};
global.fetch = function (url, opts) {
  calls.push([url, (opts || {}).method]);
  return Promise.resolve({ ok: false, json: function () { return Promise.resolve({}); } });
};

const p = generateToken(btn);
if (btn.disabled !== true) { throw new Error('button not disabled before the network call'); }

p.then(function () {
  if (btn.disabled !== false) { throw new Error('button left disabled after a failed request'); }
  if (calls.indexOf('refreshTokenList') !== -1) { throw new Error('refreshTokenList should not run on failure'); }
}).catch(function (e) { console.error(e); process.exitCode = 1; });
"""
    )
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_generate_token_button_reenables_after_a_network_failure_not_just_an_http_error():
    # Same real gap and fix as buySeat/removeSeat's own network-failure
    # test above, in generateToken.
    js = frontend._settings_html()
    fn = _extract_js_function(js, "generateToken")
    harness = (
        fn
        + """
const input = { value: 'CI pipeline', focus: function () {} };
const out = { innerHTML: '' };
const adminBase = '';
global.document = {
  getElementById: function (id) { return id === 'new-token-label' ? input : out; },
};
function refreshTokenList() { throw new Error('refreshTokenList must not run on a network failure'); }
global.fetch = function (url, opts) {
  return Promise.reject(new Error('network error'));
};

const btn = { disabled: false };
const p = generateToken(btn);
if (btn.disabled !== true) { throw new Error('button not disabled before the network call'); }

p.then(function () {
  throw new Error('promise should have rejected, not resolved');
}, function (err) {
  if (btn.disabled !== false) { throw new Error('button left disabled after a rejected fetch'); }
}).catch(function (e) { console.error(e); process.exitCode = 1; });
"""
    )
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_billing_actions_live_on_settings_only_not_duplicated():
    # Settings is the one canonical home for buySeat/removeSeat/
    # openBillingPortal - real money-handling code that was duplicated once
    # already (as Overview's near-identical Usage section, since removed).
    # Asserting the exact BILLING_ACTIONS_JS text appears in Settings (not just
    # "a function with this name exists there", which a hand-written copy would
    # also satisfy) and is absent from Overview locks in that it stays that
    # way. Selling credit is not here at all: it lives once, in the shared
    # credits script behind the Usage & credit pages.
    settings_js = frontend._settings_html()
    overview_js = frontend._overview_html()
    assert frontend.BILLING_ACTIONS_JS in settings_js
    assert frontend.BILLING_ACTIONS_JS not in overview_js
    for name in ("buySeat", "removeSeat", "openBillingPortal"):
        assert settings_js.count(f"async function {name}(") == 1
        assert overview_js.count(f"async function {name}(") == 0
    assert "async function buyCredit(" not in settings_js


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_parse_docs_markdown_finds_every_symbol_across_both_sections():
    # Real bug found while building this: a first version split the
    # markdown on a regex matching "#" or "##" headers (##?\s) to separate
    # ## Classes/## Functions sections, then re-tested each resulting
    # block for a leading "### " symbol header - but ##? never matches
    # "###", so every ### line stayed buried inside its enclosing section
    # block and zero symbols were ever extracted (89/89 missing against
    # this repo's own real db.py). A line-by-line scan tracking the
    # current section's kind, rather than a nested split-by-header-level
    # regex, is what actually works - this test pins that down.
    js = frontend.DOCS_HTML
    fn = _extract_js_function(js, "parseDocsMarkdown")
    markdown = (
        "# a/module.py\n\n"
        "## Classes\n\n"
        "### `Foo`\n\n"
        "*Undocumented - no docstring found.*\n\n"
        "`a/module.py:10`\n\n"
        "## Functions\n\n"
        "### `bar(x: int) -> str`\n\n"
        "Converts x to a string.\n\n"
        "*(AI-polished from the original docstring)*\n\n"
        "`a/module.py:25`\n"
    )
    harness = fn + f"""
const symbols = parseDocsMarkdown({markdown!r});
if (symbols.length !== 2) throw new Error('expected 2 symbols, got ' + symbols.length + ': ' + JSON.stringify(symbols));
if (symbols[0].kind !== 'class' || symbols[0].name !== 'Foo' || !symbols[0].isUndocumented) {{
  throw new Error('class symbol wrong: ' + JSON.stringify(symbols[0]));
}}
if (symbols[1].kind !== 'function' || symbols[1].name !== 'bar' || !symbols[1].isPolished) {{
  throw new Error('function symbol wrong: ' + JSON.stringify(symbols[1]));
}}
if (symbols[1].citation !== 'a/module.py:25') throw new Error('citation wrong: ' + symbols[1].citation);
if (symbols[1].description.indexOf('Converts x to a string') === -1) throw new Error('description missing: ' + symbols[1].description);
console.log('ok');
"""
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_billing_cadence_text_does_not_call_a_real_subscription_lapsed():
    # Real gap a peer's pixel review caught: with a subscription id present
    # but no renewal date (the Paddle lookup failed, or the subscription
    # simply has no next_billed_at), the old inline logic fell straight to
    # its "no active subscription" branch - telling a paying customer with
    # a real, live subscription that they have none, over what should be a
    # harmless Paddle hiccup. paddle_subscription_id (independent of the
    # lookup that produced subscription_renews_at) is what must gate that
    # message, not the lookup's own success or failure.
    js = frontend._credits_page(1)
    fn = _extract_js_function(js, "billingCadenceText")
    harness = fn + """
const lookupFailed = billingCadenceText({ paddle_subscription_id: 'sub_123', subscription_renews_at: null, billing_interval: null });
if (lookupFailed !== 'Billing details unavailable right now') {
  throw new Error('a live subscription with a failed lookup must not read as no subscription: ' + lookupFailed);
}
const noSubscription = billingCadenceText({ paddle_subscription_id: null, subscription_renews_at: null, billing_interval: null });
if (noSubscription !== 'No active subscription') throw new Error('wrong message for no subscription: ' + noSubscription);
const monthly = billingCadenceText({ paddle_subscription_id: 'sub_1', subscription_renews_at: '2026-10-24T00:00:00Z', billing_interval: 'month' });
if (monthly.indexOf('Billed monthly') !== 0) throw new Error('wrong monthly cadence text: ' + monthly);
const yearly = billingCadenceText({ paddle_subscription_id: 'sub_1', subscription_renews_at: '2026-10-24T00:00:00Z', billing_interval: 'year' });
if (yearly.indexOf('Billed yearly') !== 0) throw new Error('wrong yearly cadence text: ' + yearly);
console.log('ok');
"""
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_finding_identity_key_prefers_content_fingerprint_over_line():
    # Mirrors app_server/dismissed_findings.py's finding_identity_key() -
    # real gap this guards against: that Python function now prefers a
    # static-analysis finding's content_fingerprint over its exact line
    # number (so a dismissal survives a later, unrelated line shift - see
    # docs/audits/2026-10-01-static-analysis-dismissal-and-line-shift.md),
    # but this client-side copy used to check "is this already dismissed"
    # was never updated to match. Left stale, a finding dismissed under
    # its fingerprint-based key would never be recognized as dismissed
    # here and would keep reappearing in the open-findings list.
    js = frontend.SECURITY_HTML
    fn = _extract_js_function(js, "findingIdentityKey")
    harness = fn + """
const withFingerprint = findingIdentityKey('static_analysis', { path: 'a.py', line: 10, tool: 'bandit', rule_id: 'B607', content_fingerprint: 'fp-aaaa' });
const movedSameFingerprint = findingIdentityKey('static_analysis', { path: 'a.py', line: 25, tool: 'bandit', rule_id: 'B607', content_fingerprint: 'fp-aaaa' });
if (withFingerprint !== movedSameFingerprint) {
  throw new Error('identity changed across a line shift despite the same fingerprint: ' + withFingerprint + ' vs ' + movedSameFingerprint);
}
const noFingerprint = findingIdentityKey('static_analysis', { path: 'a.py', line: 10, tool: 'bandit', rule_id: 'B607' });
if (noFingerprint !== 'a.py\\x1f10\\x1fbandit\\x1fB607') {
  throw new Error('fallback-to-line identity wrong: ' + noFingerprint);
}
console.log('ok');
"""
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_low_precision_hints_are_excluded_from_overview_and_labeled_in_security_detail():
    overview_source = inspect.getsource(frontend._overview_html)
    assert "return !f.hint" in overview_source
    assert "f.hint ?" in overview_source and "Review hint" in overview_source

    detail = frontend.SECURITY_HTML
    assert "Review hint" in detail
    assert "f.hint ? 'Review hint' : sev.label" in detail


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_finding_action_button_carries_the_content_fingerprint_through_to_the_dismiss_payload():
    # findingActionButtonHtml renders a static-analysis Dismiss/Undismiss
    # button from a finding object; findingPayloadFromButton reads that
    # same button back to build the POST body /findings/dismiss sends.
    # Both must round-trip content_fingerprint - without it, every real
    # dashboard dismissal falls back to the old line-based identity
    # server-side regardless of what dismissed_findings.py prefers, since
    # the server only ever sees what this payload actually sends.
    js = frontend.SECURITY_HTML
    button_fn = _extract_js_function(js, "findingActionButtonHtml")
    payload_fn = _extract_js_function(js, "findingPayloadFromButton")
    harness = (
        "function escapeHtml(s) { return String(s); }\n"
        + button_fn
        + "\n"
        + payload_fn
        + """
const html = findingActionButtonHtml('static_analysis', { path: 'a.py', line: 10, tool: 'bandit', rule_id: 'B607', content_fingerprint: 'fp-aaaa' }, 'Dismiss', 'dismissFinding');
if (html.indexOf('data-content-fingerprint="fp-aaaa"') === -1) {
  throw new Error('button did not carry the fingerprint: ' + html);
}

// Minimal DOMTokenList-free stand-in for the button's dataset, parsed out of
// the rendered HTML above - this is what findingPayloadFromButton actually reads.
function datasetFromHtml(html) {
  const dataset = {};
  const re = /data-([a-z-]+)="([^"]*)"/g;
  let m;
  while ((m = re.exec(html)) !== null) {
    const camel = m[1].replace(/-([a-z])/g, function (_, c) { return c.toUpperCase(); });
    dataset[camel] = m[2];
  }
  return dataset;
}

const btn = { dataset: datasetFromHtml(html) };
const payload = findingPayloadFromButton(btn);
if (payload.finding.content_fingerprint !== 'fp-aaaa') {
  throw new Error('payload lost the fingerprint: ' + JSON.stringify(payload));
}

const btnNoFingerprint = { dataset: datasetFromHtml(findingActionButtonHtml('static_analysis', { path: 'a.py', line: 10, tool: 'bandit', rule_id: 'B607' }, 'Dismiss', 'dismissFinding')) };
const payloadNoFingerprint = findingPayloadFromButton(btnNoFingerprint);
if (payloadNoFingerprint.finding.content_fingerprint) {
  throw new Error('payload invented a fingerprint that was never there: ' + JSON.stringify(payloadNoFingerprint));
}
console.log('ok');
"""
    )
    result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


_CLASS_ATTR = re.compile(r'class="([^"]*)"')
_CSS_CLASS_SELECTOR = re.compile(r"\.([a-zA-Z][a-zA-Z0-9_-]*)")

_LOCKED_PREVIEW_CONSTANTS = [
    name
    for name in dir(frontend)
    if name.endswith("_LOCKED_PREVIEW") and isinstance(getattr(frontend, name), str)
]


@pytest.mark.parametrize("const_name", _LOCKED_PREVIEW_CONSTANTS)
def test_locked_preview_markup_only_uses_classes_the_stylesheet_actually_defines(const_name):
    # Real bug found in a backward audit: DOCS_LOCKED_PREVIEW hardcoded a
    # module-render markup/class shape (docs-module-title/-sub/-meta, a raw
    # <pre> body) from before a later PR restyled the real renderer -
    # those classes were deleted from STYLE, so a free-plan or
    # pre-first-scan viewer saw the teaser with broken/default styling.
    # Nothing caught it because no test checked a *_LOCKED_PREVIEW
    # constant's classes against the real stylesheet - this one does, for
    # all of them, so the same drift on WIKI_LOCKED_PREVIEW/
    # TARGETS_LOCKED_PREVIEW/SETTINGS_LOCKED_PREVIEW gets caught too.
    defined_classes = set(_CSS_CLASS_SELECTOR.findall(frontend.STYLE))
    markup = getattr(frontend, const_name)
    used_classes = {
        cls
        for attr_value in _CLASS_ATTR.findall(markup)
        for cls in attr_value.split()
    }
    missing = used_classes - defined_classes
    assert not missing, f"{const_name} uses classes not defined in STYLE: {sorted(missing)}"
