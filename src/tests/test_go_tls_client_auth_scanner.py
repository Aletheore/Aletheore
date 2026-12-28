from pathlib import Path

from aletheore.static_analysis import _SCANNERS
from aletheore.static_analysis.go_tls_client_auth_scanner import _analyze, check_go_tls_client_auth


def _write_go(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "server.go"
    path.write_text(source, encoding="utf-8")
    return path


def test_reports_request_client_cert_with_noop_verifier_and_client_ca(tmp_path):
    path = _write_go(
        tmp_path,
        'package sample\n'
        'import (tlsalias "crypto/tls"; "crypto/x509")\n'
        'func setup() {\n'
        ' cfg := &tlsalias.Config{}\n'
        ' cfg.ClientCAs = x509.NewCertPool()\n'
        ' cfg.ClientAuth = tlsalias.RequestClientCert\n'
        ' cfg.VerifyConnection = func(cs tlsalias.ConnectionState) error { return nil }\n'
        '}\n',
    )

    findings, reason = _analyze(path, "server.go")
    assert reason is None
    assert len(findings) == 1
    assert findings[0]["line"] == 6
    assert findings[0]["confidence"] == "LOW"
    assert findings[0]["cwe"] == ["CWE-295"]


def test_safe_or_incomplete_tls_configurations_stay_quiet(tmp_path):
    path = _write_go(
        tmp_path,
        'package sample\n'
        'import ("crypto/tls"; "crypto/x509"; "errors")\n'
        'func setup() {\n'
        ' verified := &tls.Config{}\n'
        ' verified.ClientCAs = x509.NewCertPool()\n'
        ' verified.ClientAuth = tls.RequireAndVerifyClientCert\n'
        ' verified.VerifyConnection = func(cs tls.ConnectionState) error { return errors.New("reject") }\n'
        ' noCA := &tls.Config{}\n'
        ' noCA.ClientAuth = tls.RequestClientCert\n'
        ' noVerifier := &tls.Config{}\n'
        ' noVerifier.ClientCAs = x509.NewCertPool()\n'
        ' noVerifier.ClientAuth = tls.RequestClientCert\n'
        '}\n',
    )

    findings, reason = _analyze(path, "server.go")

    assert reason is None
    assert findings == []


def test_replacing_config_receiver_clears_prior_security_facts(tmp_path):
    path = _write_go(
        tmp_path,
        'package sample\n'
        'import ("crypto/tls"; "crypto/x509")\n'
        'func setup() {\n'
        ' cfg := &tls.Config{}\n'
        ' cfg.ClientCAs = x509.NewCertPool()\n'
        ' cfg.ClientAuth = tls.RequestClientCert\n'
        ' cfg.VerifyConnection = func(cs tls.ConnectionState) error { return nil }\n'
        ' cfg = &tls.Config{}\n'
        '}\n',
    )

    findings, reason = _analyze(path, "server.go")

    assert reason is None
    assert findings == []


def test_clearing_client_ca_pool_removes_stale_security_fact(tmp_path):
    path = _write_go(
        tmp_path,
        'package sample\n'
        'import ("crypto/tls"; "crypto/x509")\n'
        'func setup() {\n'
        ' cfg := &tls.Config{}\n'
        ' cfg.ClientCAs = x509.NewCertPool()\n'
        ' cfg.ClientAuth = tls.RequestClientCert\n'
        ' cfg.VerifyConnection = func(cs tls.ConnectionState) error { return nil }\n'
        ' cfg.ClientCAs = nil\n'
        '}\n',
    )

    findings, reason = _analyze(path, "server.go")

    assert reason is None
    assert findings == []


def test_tls_config_literals_track_client_auth_ca_pool_and_verifier(tmp_path):
    path = _write_go(
        tmp_path,
        'package sample\n'
        'import ("crypto/tls"; "crypto/x509"; "errors")\n'
        'func setup(pool *x509.CertPool) {\n'
        ' unsafe := &tls.Config{ClientCAs: pool, ClientAuth: tls.RequestClientCert, VerifyConnection: func(cs tls.ConnectionState) error { return nil }}\n'
        ' verified := &tls.Config{ClientCAs: pool, ClientAuth: tls.RequireAndVerifyClientCert, VerifyConnection: func(cs tls.ConnectionState) error { return nil }}\n'
        ' noPool := &tls.Config{ClientCAs: nil, ClientAuth: tls.RequestClientCert, VerifyConnection: func(cs tls.ConnectionState) error { return nil }}\n'
        '}\n',
    )

    findings, reason = _analyze(path, "server.go")

    assert reason is None
    assert len(findings) == 1
    assert findings[0]["line"] == 4


def test_registered_and_repository_scanner_detects_cached_style_case(tmp_path):
    assert ("go_tls_client_auth", check_go_tls_client_auth) in _SCANNERS
    source = (
        'package sample\n'
        'import ("crypto/tls"; "crypto/x509")\n'
        'func configure() {\n'
        ' cfg := &tls.Config{}\n'
        ' cfg.ClientCAs = x509.NewCertPool()\n'
        ' cfg.ClientAuth = tls.RequestClientCert\n'
        ' cfg.VerifyConnection = func(cs tls.ConnectionState) error { return nil }\n'
        '}\n'
    )
    _write_go(tmp_path, source)

    result = check_go_tls_client_auth(tmp_path)

    assert result["checked"] is True
    assert [finding["line"] for finding in result["findings"]] == [6]
