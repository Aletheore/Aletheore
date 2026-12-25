from pathlib import Path

import pytest
import yaml

from aletheore.static_analysis.taint_models import materialize_semgrep_rules
from aletheore.static_analysis.graph_taint_models import is_sensitive_request_source


@pytest.mark.parametrize(("language", "text"), [
    ("python", "request.body.read()"),
    ("javascript", "req.body"),
    ("go", "r.Body"),
    ("java", "request.getInputStream()"),
    ("csharp", "Request.Body"),
    ("php", "file_get_contents('php://input')"),
    ("ruby", "request.raw_post"),
    ("kotlin", "call.receive<LoginRequest>()"),
    ("swift", "req.content"),
    ("rust", "req.body()"),
    ("c", 'getenv("PASSWORD")'),
    ("cpp", 'std::getenv("API_TOKEN")'),
    ("cpp", "request.body"),
])
def test_shared_sensitive_data_models_cover_supported_language_sources(language, text):
    assert is_sensitive_request_source(language, text)


def test_shared_sensitive_data_models_keep_ordinary_queries_and_literals_quiet():
    assert not is_sensitive_request_source("python", 'request.args.get("search")')
    assert not is_sensitive_request_source("javascript", 'req.query.search')
    assert not is_sensitive_request_source("python", '"password reset page"')


def test_high_traffic_security_rules_use_shared_source_sanitizer_models():
    root = Path(__file__).resolve().parents[1] / "aletheore" / "static_analysis"
    expected = {
        "javascript-nosql-injection": ("javascript.nosql_request_document",),
        "csharp-nosql-injection": ("csharp.aspnet_request",),
        "c-nosql-injection": ("c.web_request_fields",),
        "cpp-nosql-injection": ("cpp.web_request_fields",),
        "go-nosql-injection": ("go.net_http_request_fields",),
        "jvm-nosql-injection": ("java.servlet_request_fields",),
        "php-nosql-injection": ("php.web_request_fields",),
        "php-sql-user-input": ("php.web_request_fields", "php.sql_string_sanitizer"),
        "ruby-nosql-injection": ("ruby.rails_request_params",),
        "ruby-shell-command-request": ("ruby.shell_execution_input", "ruby.shell_string_sanitizer"),
        "rust-nosql-injection": ("rust.cli_and_query_input",),
        "swift-nosql-injection": ("swift.external_input",),
        "javascript-ldap-injection": ("javascript.web_request_fields", "javascript.ldap_filter_escape"),
        "c-ldap-injection": ("c.command_line_environment",),
        "cpp-ldap-injection": ("cpp.command_line_environment",),
        "csharp-ldap-injection": ("csharp.aspnet_request",),
        "go-ldap-injection": ("go.net_http_request_fields",),
        "jvm-ldap-injection": ("java.servlet_request_fields", "java.ldap_filter_escape"),
        "php-ldap-injection": ("php.web_request_fields",),
        "python-ldap-injection": (
            "python.flask_request", "python.django_request", "python.fastapi_request",
            "python.ldap_filter_escape",
        ),
        "ruby-ldap-injection": ("ruby.rails_request_params",),
        "rust-ldap-injection": ("rust.cli_and_query_input",),
        "swift-ldap-injection": ("swift.external_input",),
        "java-jndi-injection": ("java.servlet_request_fields",),
        "python-exception-text-in-http-response": ("python.exception_value",),
        "javascript-exception-text-in-http-response": ("javascript.exception_value",),
        "java-exception-text-in-http-response": ("java.exception_value",),
        "java-xpath-injection": ("java.servlet_request_fields",),
        "javascript-xpath-injection": ("javascript.browser_url_input",),
        "go-xpath-injection": ("go.net_http_request_fields",),
        "rust-xpath-injection": ("rust.cli_and_query_input",),
        "c-xpath-injection": ("c.cgi_request_fields",),
        "cpp-xpath-injection": ("cpp.cgi_request_fields",),
        "swift-xpath-injection": ("swift.external_input",),
        "ruby-xpath-injection": ("ruby.rails_request_params",),
        "php-xpath-injection": ("php.web_request_fields",),
        "csharp-xpath-injection": ("csharp.aspnet_request",),
        "path-traversal-javascript-hint": (
            "javascript.web_request_fields", "javascript.path_containment",
        ),
        "path-traversal-typescript-hint": (
            "javascript.web_request_fields", "javascript.path_containment",
        ),
        "path-traversal-go-hint": (
            "go.net_http_request_fields", "go.gin_request_fields", "go.request_body_fields",
            "go.path_containment",
        ),
        "path-traversal-kotlin-hint": (
            "kotlin.web_request_fields", "java.path_containment",
        ),
        "path-traversal-ruby-hint": ("ruby.rails_request_params", "ruby.path_containment"),
        "path-traversal-php-hint": ("php.web_request_fields", "php.path_containment"),
        "path-traversal-csharp-hint": ("csharp.aspnet_request", "csharp.path_containment"),
        "path-traversal-rust-hint": ("rust.cli_and_query_input", "rust.path_containment"),
        "path-traversal-swift-hint": ("swift.external_input", "swift.path_containment"),
        "csharp-process-start-command-injection": (
            "csharp.aspnet_request", "csharp.process_environment",
        ),
        "sql-injection-c-hint": (
            "c.external_input", "c.command_line_environment", "c.web_request_fields",
            "c.numeric_scalar", "c.mysql_sql_escape",
        ),
        "sql-injection-cpp-hint": ("cpp.external_input", "cpp.web_request_fields", "cpp.numeric_scalar"),
        "path-traversal-c-hint": ("c.command_line_environment", "c.path_containment"),
        "path-traversal-cpp-hint": ("cpp.command_line_environment", "cpp.path_containment"),
        "ssrf-c-hint": ("c.command_line_environment",),
        "ssrf-cpp-hint": ("cpp.command_line_environment",),
        "command-injection-c-hint": ("c.command_line_environment", "c.numeric_scalar"),
        "command-injection-cpp-hint": ("cpp.command_line_environment", "cpp.numeric_scalar"),
        "command-injection-java-taint-hint": (
            "java.servlet_request_fields", "java.spring_handler_parameters",
            "java.process_environment", "java.numeric_scalar",
        ),
        "command-injection-csharp-hint": (
            "csharp.aspnet_request", "csharp.process_environment", "csharp.numeric_scalar",
        ),
        "python-command-injection": (
            "python.flask_request", "python.django_request", "python.fastapi_request",
            "python.interactive_input", "python.process_environment", "python.numeric_scalar",
            "python.shell_argument",
        ),
        "command-injection-ruby-hint": (
            "ruby.rails_request_params", "ruby.process_environment", "ruby.numeric_scalar",
            "ruby.shell_argument",
        ),
        "command-injection-php-hint": (
            "php.web_request_fields", "php.process_environment", "php.numeric_scalar",
            "php.shell_argument",
        ),
        "path-traversal-python-hint": (
            "python.flask_request", "python.django_request", "python.fastapi_request",
            "python.interactive_input", "python.path_containment",
        ),
        "path-traversal-java-hint": (
            "java.servlet_request_fields", "java.spring_handler_parameters", "java.path_containment",
        ),
        "ssrf-java-hint": (
            "java.servlet_request_fields", "java.spring_handler_parameters",
        ),
        "sql-injection-java-hint": (
            "java.servlet_request_fields", "java.spring_handler_parameters", "java.numeric_scalar",
        ),
        "sql-injection-rust-hint": ("rust.cli_and_query_input", "rust.numeric_scalar"),
        "c-xss-taint": ("c.cgi_request_fields", "c.html_xml_sanitizer"),
        "cpp-xss-taint": ("cpp.cgi_request_fields", "cpp.html_xml_sanitizer"),
        "csharp-xss-taint": ("csharp.aspnet_request", "csharp.html_encode"),
        "go-responsewriter-reflected-xss": ("go.net_http_request_fields", "go.html_output_sanitizer"),
        "go-xss-taint": ("go.net_http_request_fields", "go.template_html_sanitizer"),
        "java-xss-taint": ("java.servlet_request_fields", "java.html_encoder"),
        "javascript-xss-taint": (
            "javascript.web_request_fields", "javascript.browser_html_sources", "javascript.html_sanitizer",
        ),
        "kotlin-xss-taint": ("kotlin.web_request_fields", "kotlin.html_encode"),
        "php-xss-taint": ("php.web_request_fields", "php.html_encode"),
        "python-xss-taint": (
            "python.flask_request", "python.django_request", "python.fastapi_request", "python.html_escape",
        ),
        "ruby-xss-taint": ("ruby.rails_request_params", "ruby.html_escape"),
        "rust-xss-taint": ("rust.cli_and_query_input", "rust.html_sanitizer"),
        "swift-xss-taint": ("swift.external_input", "swift.html_sanitizer"),
        "python-archive-path-traversal": (
            "archive.python_member_name", "archive.python_member_basename",
        ),
        "javascript-archive-path-traversal": (
            "archive.javascript_member_name", "archive.javascript_member_basename",
        ),
        "go-archive-path-traversal": ("archive.go_member_name", "archive.go_member_basename"),
        "java-archive-path-traversal": ("archive.java_member_name", "archive.java_member_basename"),
    }
    found = {}
    for path in (root / "semgrep_rules").glob("*.yaml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for rule in document.get("rules", []):
            rule_id = rule.get("id")
            if rule_id not in expected:
                continue
            metadata = rule.get("metadata") or {}
            found[rule_id] = rule
            source_models = metadata.get("taint_source_models") or []
            sanitizer_models = metadata.get("taint_sanitizer_models") or []
            required = expected[rule_id]
            sanitizer_suffixes = {
                "numeric_scalar", "shell_argument", "path_containment", "html_sanitizer",
                "html_output_sanitizer", "template_html_sanitizer", "html_xml_sanitizer",
                    "html_encoder", "html_encode", "html_escape", "ldap_filter_escape",
                    "mysql_sql_escape", "sql_string_sanitizer", "shell_string_sanitizer",
                "python_member_basename", "javascript_member_basename", "go_member_basename",
                "java_member_basename",
            }
            assert tuple(source_models) == tuple(
                item for item in required if item.rsplit(".", 1)[-1] not in sanitizer_suffixes
            )
            assert tuple(sanitizer_models) == tuple(
                item for item in required if item.rsplit(".", 1)[-1] in sanitizer_suffixes
            )
            assert "pattern-sources" not in rule
            assert "pattern-sanitizers" not in rule
    assert set(found) == set(expected)


def test_materializes_shared_sources_and_sanitizers_deterministically(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    rules_file = rules_dir / "example.yaml"
    rules_file.write_text(
        "rules:\n"
        "  - id: example\n"
        "    languages: [python]\n"
        "    mode: taint\n"
        "    metadata:\n"
        "      taint_source_models: [python.request]\n"
        "      taint_sanitizer_models: [python.scalar]\n"
        "    pattern-sinks:\n"
        "      - pattern: sink($VALUE)\n",
        encoding="utf-8",
    )
    models_path = tmp_path / "models.yaml"
    models_path.write_text(
        yaml.safe_dump(
            {
                "models": {
                    "python.request": {"pattern-sources": [{"pattern": "request.args[...]"}]},
                    "python.scalar": {"pattern-sanitizers": [{"pattern": "int($VALUE)"}]},
                }
            }
        ),
        encoding="utf-8",
    )

    first = materialize_semgrep_rules(rules_dir, models_path, tmp_path / "out", combined_config=True)
    second = materialize_semgrep_rules(rules_dir, models_path, tmp_path / "out", combined_config=True)
    compiled = yaml.safe_load((first / "example.yaml").read_text(encoding="utf-8"))["rules"][0]
    combined = yaml.safe_load(first.with_suffix(".yaml").read_text(encoding="utf-8"))["rules"]

    assert first == second
    assert combined == [compiled]
    assert compiled["pattern-sources"] == [{"pattern": "request.args[...]"}]
    assert compiled["pattern-sanitizers"] == [{"pattern": "int($VALUE)"}]
    assert "taint_source_models" not in compiled["metadata"]


def test_combined_semgrep_config_preserves_every_materialized_rule(tmp_path):
    root = Path(__file__).resolve().parents[1] / "aletheore" / "static_analysis"
    compiled_dir = materialize_semgrep_rules(
        root / "semgrep_rules", root / "taint_models.yaml", tmp_path, combined_config=True,
    )
    shards = [
        rule
        for path in sorted(compiled_dir.glob("*.yaml"))
        for rule in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("rules", [])
    ]
    combined = yaml.safe_load(compiled_dir.with_suffix(".yaml").read_text(encoding="utf-8")) or {}

    assert combined.get("rules") == shards
    assert len({rule["id"] for rule in combined["rules"]}) == len(combined["rules"])


def test_unknown_taint_model_fails_compilation(tmp_path):
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "example.yaml").write_text(
        "rules:\n  - id: example\n    metadata:\n      taint_source_models: [python.missing]\n",
        encoding="utf-8",
    )
    models_path = tmp_path / "models.yaml"
    models_path.write_text("models: {}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unknown taint model"):
        materialize_semgrep_rules(rules_dir, models_path, tmp_path / "out")


def test_python_path_model_includes_realpath_containment_checks(tmp_path):
    root = Path(__file__).resolve().parents[1] / "aletheore" / "static_analysis"
    compiled_dir = materialize_semgrep_rules(root / "semgrep_rules", root / "taint_models.yaml", tmp_path)
    document = yaml.safe_load((compiled_dir / "path-traversal.yaml").read_text(encoding="utf-8"))
    rule = next(item for item in document["rules"] if item["id"] == "path-traversal-python-hint")
    sanitizers = rule["pattern-sanitizers"]
    assert any("os.path.commonpath" in str(pattern) for pattern in sanitizers)
    assert any("is_relative_to" in str(pattern) for pattern in sanitizers)
