from pathlib import Path

from aletheore.static_analysis import _SCANNERS, _deduplicate_native_rule_candidates
from aletheore.static_analysis.network_timeout_scanner import _analyze, check_network_timeouts


FIXTURES = Path(__file__).parent / "fixtures" / "semgrep"


def _annotated_lines(path: Path, annotation: str) -> set[int]:
    return {
        number
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if annotation in line
    }


def test_native_network_timeout_scanner_matches_existing_language_fixtures():
    assert ("network_timeouts", check_network_timeouts) in _SCANNERS
    fixture_names = (
        "python-http-no-timeout.py",
        "javascript-http-no-timeout.js",
        "javascript-http-no-timeout.ts",
        "go-http-no-timeout.go",
        "java-http-no-timeout.java",
    )
    for name in fixture_names:
        fixture = FIXTURES / name
        findings, reason = _analyze(fixture, name)
        assert reason is None, (name, reason)
        assert {finding["line"] for finding in findings} == _annotated_lines(fixture, "ruleid:"), name
        assert not ({finding["line"] for finding in findings} & _annotated_lines(fixture, "ok:")), name


def test_native_subprocess_timeout_scanner_matches_existing_language_fixtures():
    fixture_names = (
        "python-subprocess-no-timeout.py",
        "javascript-subprocess-no-timeout.js",
        "javascript-subprocess-no-timeout.ts",
        "go-subprocess-no-timeout.go",
    )
    for name in fixture_names:
        fixture = FIXTURES / name
        findings, reason = _analyze(fixture, name)
        assert reason is None, (name, reason)
        assert {finding["line"] for finding in findings} == _annotated_lines(fixture, "ruleid:"), name
        assert not ({finding["line"] for finding in findings} & _annotated_lines(fixture, "ok:")), name


def test_python_import_aliases_and_direct_import_timeout_control(tmp_path):
    source = tmp_path / "client.py"
    source.write_text(
        "import requests as http\n"
        "from requests import get as fetch\n"
        "http.get(url)\n"
        "fetch(url, timeout=4)\n",
        encoding="utf-8",
    )
    result = check_network_timeouts(tmp_path)
    assert [(item["rule_id"], item["line"]) for item in result["findings"]] == [
        ("python-http-no-timeout", 3)
    ]


def test_python_requests_session_methods_are_checked_without_flagging_other_objects(tmp_path):
    source = tmp_path / "client.py"
    source.write_text(
        """import requests as http
from requests import Session as ClientSession
session = http.Session()
session.get(url)
session.post(url, timeout=3)
ClientSession().request('GET', url)
ordinary = object()
ordinary.get(url)
reassigned = http.Session()
reassigned = object()
reassigned.get(url)
""",
        encoding="utf-8",
    )

    result = check_network_timeouts(tmp_path)

    assert [(item["line"], item["rule_id"]) for item in result["findings"]] == [
        (4, "python-http-no-timeout"),
        (6, "python-http-no-timeout"),
    ]


def test_go_import_alias_is_resolved_and_client_methods_are_quiet(tmp_path):
    source = tmp_path / "client.go"
    source.write_text(
        'package sample\nimport web "net/http"\n'
        'func run(url string, c *web.Client) { web.Get(url); c.Do(nil) }\n',
        encoding="utf-8",
    )
    result = check_network_timeouts(tmp_path)
    assert [(item["rule_id"], item["line"]) for item in result["findings"]] == [
        ("go-http-no-timeout", 3)
    ]


def test_java_connection_needs_both_connect_and_read_timeout_on_same_value(tmp_path):
    source = tmp_path / "Client.java"
    source.write_text(
        "class Client {\n"
        "  void run(String url) throws Exception {\n"
        "    URLConnection bounded = new URL(url).openConnection();\n"
        "    bounded.setConnectTimeout(1000);\n"
        "    bounded.setReadTimeout(1000);\n"
        "    URLConnection partial = new URL(url).openConnection();\n"
        "    partial.setConnectTimeout(1000);\n"
        "    new URL(url).openConnection();\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    result = check_network_timeouts(tmp_path)
    assert [(item["rule_id"], item["line"]) for item in result["findings"]] == [
        ("java-http-no-timeout", 6),
        ("java-http-no-timeout", 8),
    ]


def test_java_http_client_request_timeout_uses_builder_and_send_shapes(tmp_path):
    source = tmp_path / "Client.java"
    source.write_text(
        """class Client {
  void run(URI uri) throws Exception {
    HttpClient client = HttpClient.newHttpClient();
    HttpRequest safe = HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(5)).build();
    client.send(safe, BodyHandlers.ofString());
    HttpRequest unbounded = HttpRequest.newBuilder(uri).build();
    client.send(unbounded, BodyHandlers.ofString());
    client.send(HttpRequest.newBuilder(uri).build(), BodyHandlers.ofString());
    HttpRequest.Builder builder = HttpRequest.newBuilder(uri);
    builder.timeout(Duration.ofSeconds(5));
    client.send(builder.build(), BodyHandlers.ofString());
    OtherClient other = new OtherClient();
    other.send(HttpRequest.newBuilder(uri).build(), BodyHandlers.ofString());
  }
}
""",
        encoding="utf-8",
    )

    findings, reason = _analyze(source, source.name)

    assert reason is None
    assert [(item["line"], item["rule_id"]) for item in findings] == [
        (7, "java-http-no-timeout"),
        (8, "java-http-no-timeout"),
    ]


def test_axios_timeout_config_uses_each_method_call_shape(tmp_path):
    source = tmp_path / "client.ts"
    source.write_text(
        'import axios from "axios";\n'
        'axios.get("/items", { timeout: 5000 });\n'
        'axios.delete("/items/1", { timeout: 5000 });\n'
        'axios.post("/items", body, { timeout: 5000 });\n'
        'axios.put("/items/1", body, { timeout: 5000 });\n'
        'axios.patch("/items/1", body, { timeout: 5000 });\n'
        'axios.request({ url: "/items", timeout: 5000 });\n'
        'axios.get("/unbounded");\n'
        'axios.post("/unbounded", body);\n'
        'axios.request({ url: "/unbounded" });\n',
        encoding="utf-8",
    )

    result = check_network_timeouts(tmp_path)

    assert [(item["line"], item["rule_id"]) for item in result["findings"]] == [
        (8, "javascript-http-no-timeout"),
        (9, "javascript-http-no-timeout"),
        (10, "javascript-http-no-timeout"),
    ]



def test_native_finding_is_primary_when_semgrep_reports_the_same_call():
    native = {
        "tool": "aletheore_network_timeout",
        "rule_id": "python-http-no-timeout",
        "path": "client.py",
        "line": 7,
        "category": "reliability",
        "confidence": "MEDIUM",
    }
    semgrep = {**native, "tool": "semgrep"}
    for candidates in ([semgrep, native], [native, semgrep]):
        findings = _deduplicate_native_rule_candidates([dict(item) for item in candidates])
        assert len(findings) == 1
        assert findings[0]["tool"] == "aletheore_network_timeout"
        assert findings[0]["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_subprocess_finding_is_primary_when_semgrep_reports_same_call():
    native = {
        "tool": "aletheore_subprocess_timeout",
        "rule_id": "python-subprocess-no-timeout",
        "path": "client.py",
        "line": 7,
        "category": "reliability",
        "confidence": "LOW",
        "severity": "info",
    }
    semgrep = {**native, "tool": "semgrep"}
    findings = _deduplicate_native_rule_candidates([semgrep, native])
    assert len(findings) == 1
    assert findings[0]["tool"] == "aletheore_subprocess_timeout"
    assert findings[0]["severity"] == "info"
    assert findings[0]["confidence"] == "LOW"
    assert findings[0]["corroborating_evidence"][0]["tool"] == "semgrep"


def test_axios_timeout_config_uses_each_method_call_shape(tmp_path):
    source = tmp_path / "client.ts"
    source.write_text(
        'import axios from "axios";\n'
        'axios.get("/items", { timeout: 5000 });\n'
        'axios.delete("/items/1", { timeout: 5000 });\n'
        'axios.post("/items", body, { timeout: 5000 });\n'
        'axios.put("/items/1", body, { timeout: 5000 });\n'
        'axios.patch("/items/1", body, { timeout: 5000 });\n'
        'axios.request({ url: "/items", timeout: 5000 });\n'
        'axios.get("/unbounded");\n'
        'axios.post("/unbounded", body);\n'
        'axios.request({ url: "/unbounded" });\n',
        encoding="utf-8",
    )

    result = check_network_timeouts(tmp_path)

    assert [(item["line"], item["rule_id"]) for item in result["findings"]] == [
        (8, "javascript-http-no-timeout"),
        (9, "javascript-http-no-timeout"),
        (10, "javascript-http-no-timeout"),
    ]
