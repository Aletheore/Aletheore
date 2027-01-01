from pathlib import Path

from aletheore.static_analysis import _SCANNERS
from aletheore.static_analysis.python_tls_hostname_scanner import (
    _analyze_project,
    check_python_tls_hostname_consistency,
)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_detects_same_hostname_resolved_with_idna2008_but_passed_raw_to_tls(tmp_path):
    _write(
        tmp_path / "resolver.py",
        """
import idna
def getaddrinfo(host):
    encoded_host = idna.encode(host, uts46=True)
    return backend.getaddrinfo(encoded_host)
def connect_tcp(remote_host):
    target_host = str(remote_host)
    getaddrinfo(target_host)
    return TLSStream.wrap(None, hostname=remote_host)
""",
    )
    _write(
        tmp_path / "tls.py",
        """
class TLSStream:
    def wrap(self, stream, hostname):
        return self.context.wrap_bio(stream, server_hostname=hostname)
""",
    )
    findings, skipped = _analyze_project(tmp_path)

    assert skipped == []
    assert len(findings) == 1
    assert findings[0]["path"] == "resolver.py"
    assert findings[0]["rule_id"] == "python-idna-dns-tls-hostname-mismatch"
    assert findings[0]["evidence"]["resolver_path"] == "resolver.py"
    assert findings[0]["cwe"] == ["CWE-297"]


def test_quiets_normalized_tls_hostname_and_unrelated_fixed_hostname(tmp_path):
    _write(
        tmp_path / "resolver.py",
        """
import idna
def getaddrinfo(host):
    return backend.getaddrinfo(idna.encode(host, uts46=True))
def normalized(remote_host):
    getaddrinfo(remote_host)
    return TLSStream.wrap(None, hostname=remote_host)
def unrelated(remote_host):
    getaddrinfo(remote_host)
    return TLSStream.wrap(None, hostname="fixed.example")
""",
    )
    _write(
        tmp_path / "tls.py",
        """
class TLSStream:
    def wrap(self, stream, hostname):
        server_hostname = idna2008_resolve(hostname)
        return self.context.wrap_bio(stream, server_hostname=server_hostname)
""",
    )
    findings, skipped = _analyze_project(tmp_path)

    assert skipped == []
    assert findings == []


def test_traces_raw_hostname_alias_into_tls_wrapper(tmp_path):
    _write(
        tmp_path / "resolver.py",
        "import idna\n"
        "def getaddrinfo(host):\n"
        "    return backend.getaddrinfo(idna.encode(host, uts46=True))\n"
        "def connect(remote_host):\n"
        "    getaddrinfo(remote_host)\n"
        "    return TLSStream.wrap(None, hostname=remote_host)\n",
    )
    _write(
        tmp_path / "tls.py",
        "class TLSStream:\n"
        "    def wrap(self, stream, hostname):\n"
        "        raw = hostname\n"
        "        return self.context.wrap_bio(stream, server_hostname=raw)\n",
    )
    findings, skipped = _analyze_project(tmp_path)

    assert skipped == []
    assert len(findings) == 1


def test_unrelated_fixed_idna_normalization_does_not_prove_request_hostname_normalized(tmp_path):
    _write(
        tmp_path / "resolver.py",
        "import idna\n"
        "def getaddrinfo(host):\n"
        '    fixed = idna.encode("fixed.example", uts46=True)\n'
        "    return backend.getaddrinfo(host)\n"
        "def connect(remote_host):\n"
        "    getaddrinfo(remote_host)\n"
        "    return TLSStream.wrap(None, hostname=remote_host)\n",
    )
    _write(
        tmp_path / "tls.py",
        "class TLSStream:\n"
        "    def wrap(self, stream, hostname):\n"
        "        return self.context.wrap_bio(stream, server_hostname=hostname)\n",
    )
    findings, skipped = _analyze_project(tmp_path)

    assert skipped == []
    assert findings == []


def test_reassignment_to_raw_hostname_invalidates_idna_normalization_fact(tmp_path):
    _write(
        tmp_path / "resolver.py",
        "import idna\n"
        "def getaddrinfo(host):\n"
        "    encoded = idna.encode(host, uts46=True)\n"
        "    encoded = host\n"
        "    return backend.getaddrinfo(encoded)\n"
        "def connect(remote_host):\n"
        "    getaddrinfo(remote_host)\n"
        "    return TLSStream.wrap(None, hostname=remote_host)\n",
    )
    _write(
        tmp_path / "tls.py",
        "class TLSStream:\n"
        "    def wrap(self, stream, hostname):\n"
        "        return self.context.wrap_bio(stream, server_hostname=hostname)\n",
    )
    findings, skipped = _analyze_project(tmp_path)

    assert skipped == []
    assert findings == []


def test_conditional_idna_assignment_does_not_prove_resolver_normalizes_every_path(tmp_path):
    _write(
        tmp_path / "resolver.py",
        "import idna\n"
        "def getaddrinfo(host, use_idna):\n"
        "    resolved = host\n"
        "    if use_idna:\n"
        "        resolved = idna.encode(host, uts46=True)\n"
        "    return backend.getaddrinfo(resolved)\n"
        "def connect(remote_host, use_idna):\n"
        "    getaddrinfo(remote_host, use_idna)\n"
        "    return TLSStream.wrap(None, hostname=remote_host)\n",
    )
    _write(
        tmp_path / "tls.py",
        "class TLSStream:\n"
        "    def wrap(self, stream, hostname):\n"
        "        return self.context.wrap_bio(stream, server_hostname=hostname)\n",
    )
    findings, skipped = _analyze_project(tmp_path)

    assert skipped == []
    assert len(findings) == 1


def test_normalized_hostname_alias_reaches_dns_lookup(tmp_path):
    _write(
        tmp_path / "resolver.py",
        "import idna\n"
        "def getaddrinfo(host):\n"
        "    encoded = idna.encode(host, uts46=True)\n"
        "    dns_host = encoded\n"
        "    return backend.getaddrinfo(dns_host)\n"
        "def connect(remote_host):\n"
        "    getaddrinfo(remote_host)\n"
        "    return TLSStream.wrap(None, hostname=remote_host)\n",
    )
    _write(
        tmp_path / "tls.py",
        "class TLSStream:\n"
        "    def wrap(self, stream, hostname):\n"
        "        return self.context.wrap_bio(stream, server_hostname=hostname)\n",
    )
    findings, skipped = _analyze_project(tmp_path)

    assert skipped == []
    assert len(findings) == 1


def test_registered_and_repository_scanner_reports_same_project_candidate(tmp_path):
    assert ("python_tls_hostname_consistency", check_python_tls_hostname_consistency) in _SCANNERS
    _write(
        tmp_path / "resolver.py",
        "import idna\ndef getaddrinfo(host):\n encoded = idna.encode(host, uts46=True)\n return backend.getaddrinfo(encoded)\ndef connect(remote_host):\n getaddrinfo(remote_host)\n return TLSStream.wrap(None, hostname=remote_host)\n",
    )
    _write(
        tmp_path / "tls.py",
        "class TLSStream:\n def wrap(self, stream, host):\n  return ssl.wrap_bio(stream, server_hostname=host)\n",
    )
    result = check_python_tls_hostname_consistency(tmp_path)

    assert result["checked"] is True
    assert [item["path"] for item in result["findings"]] == ["resolver.py"]
