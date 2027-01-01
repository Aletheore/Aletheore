from email.message import Message

import aletheore.dast as dast


class _Response:
    status = 200

    def __init__(self):
        self.headers = Message()
        self.headers["Content-Type"] = "text/html; charset=utf-8"

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit):
        return b"<html><body>page</body></html>"


class _Opener:
    def open(self, _request, timeout):
        assert timeout > 0
        return _Response()


def test_csp_first_duplicate_directive_wins():
    assert dast._weak_script_csp(["script-src 'unsafe-inline'; script-src 'self'"]) == ["unsafe-inline"]
    assert dast._weak_script_csp(["script-src 'self'; script-src 'unsafe-inline'"]) == []


def test_scheme_sources_are_broad_script_sources():
    assert dast._weak_script_csp(["script-src https:"]) == ["wildcard script source"]
    assert dast._weak_script_csp(["script-src 'self' https:"]) == ["wildcard script source"]


def test_script_src_elem_does_not_restrict_eval():
    assert dast._weak_script_csp(["script-src-elem 'self'"]) == ["unsafe-eval", "unsafe-inline"]


def test_nonce_does_not_allow_inline_event_handlers():
    assert dast._weak_script_csp([
        "script-src 'self'; script-src-elem 'self'; script-src-attr 'unsafe-inline' 'nonce-abc'"
    ]) == ["unsafe-inline"]
    assert dast._weak_script_csp(["script-src 'unsafe-inline' 'nonce-abc'"]) == ["unsafe-inline"]


def test_missing_csp_header_reports_missing_and_ineffective_policy(monkeypatch):
    monkeypatch.setattr(dast, "_NO_REDIRECT_OPENER", _Opener())

    result = dast._inspect({"method": "GET", "path": "/page"}, "http://example.test", 1.0, {})
    findings = {finding["rule_id"]: finding for finding in result["findings"]}

    assert "missing-csp" in findings
    assert findings["weak-script-csp"]["evidence"] == "no effective script directive"
