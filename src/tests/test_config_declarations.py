

def test_yaml_alias_fan_out_is_one_declaration_not_one_per_reference(tmp_path):
    import time
    from aletheore.scanner.config_declarations import detect_declarations

    env = "".join(f"      K{i}: v\n" for i in range(400))
    services = "".join(f"  s{i}:\n    environment: *e\n" for i in range(400))
    (tmp_path / "docker-compose.yml").write_text(f"x-env: &e\n  environment:\n{env}".replace("  environment:\n", "") + f"services:\n{services}")
    started = time.monotonic()
    out = detect_declarations(tmp_path)
    assert time.monotonic() - started < 20
    assert len(out["declaration_sites"]) <= 400


def test_kubernetes_envfrom_ignores_yaml_null_prefix_and_empty_namespace(tmp_path):
    from aletheore.scanner.config_declarations import detect_declarations

    (tmp_path / "k8s.yaml").write_text(
        """apiVersion: v1
kind: ConfigMap
metadata:
  name: cfg
  namespace: null
data:
  HOST: ok
---
apiVersion: v1
kind: Pod
metadata:
  name: app
  namespace:
spec:
  containers:
  - name: app
    envFrom:
    - configMapRef: {name: cfg}
      prefix: null
"""
    )
    out = detect_declarations(tmp_path)
    names = [site["name"] for site in out["declaration_sites"]]
    assert names == ["HOST"]
    assert out["declaration_coverage"]["unresolved_env_from"] == []


def test_dotenv_lines_inside_a_multiline_quoted_value_are_not_declarations(tmp_path):
    from aletheore.scanner.config_declarations import detect_declarations

    key_line = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7VJTUt9Us8cKj=="
    (tmp_path / ".env").write_text(
        "API_URL=https://example.test\n"
        'PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\n'
        f"{key_line}\n"
        "INSIDE_DOUBLE=part-of-the-key\n"
        '-----END PRIVATE KEY-----"\n'
        "NOTE='first line\n"
        "INSIDE_SINGLE=still quoted'\n"
        'export ESCAPED="say \\"hi\\"\n'
        'INSIDE_ESCAPED=still quoted"\n'
        'ONE_LINE="a" # "comment\n'
        "AFTER=1\n"
    )
    out = detect_declarations(tmp_path)
    assert [(d["line"], d["name"]) for d in out["declaration_sites"]] == [
        (1, "API_URL"), (2, "PRIVATE_KEY"), (6, "NOTE"), (8, "ESCAPED"), (10, "ONE_LINE"), (11, "AFTER")]
    assert key_line.rstrip("=") not in str(out)


def test_dotenv_unclosed_quote_does_not_hide_the_next_assignments(tmp_path):
    from aletheore.scanner.config_declarations import detect_declarations

    (tmp_path / ".env").write_text('BROKEN="no closing quote\nNEXT=1\nLAST=2\n')
    out = detect_declarations(tmp_path)
    assert [(d["line"], d["name"]) for d in out["declaration_sites"]] == [(1, "BROKEN"), (2, "NEXT"), (3, "LAST")]


def test_dotenv_quote_of_a_later_assignment_does_not_close_an_unclosed_value(tmp_path):
    from aletheore.scanner.config_declarations import detect_declarations

    (tmp_path / ".env").write_text(
        'BROKEN="x\nNEXT=1\nLAST="y"\n'
        'EMPTY=""\n'
        'KEY="-----BEGIN-----\nINSIDE=1\n-----END-----"  # trailing comment\n'
        "AFTER=1\n"
    )
    out = detect_declarations(tmp_path)
    assert [(d["line"], d["name"]) for d in out["declaration_sites"]] == [
        (1, "BROKEN"), (2, "NEXT"), (3, "LAST"), (4, "EMPTY"), (5, "KEY"), (8, "AFTER")]


def test_envrc_backslash_inside_single_quotes_does_not_hide_the_closing_quote(tmp_path):
    from aletheore.scanner.config_declarations import detect_declarations

    text = "A='first\nends\\'\nB=1\nC='\n'\nAFTER=2\n"
    (tmp_path / ".envrc").write_text(text)
    (tmp_path / ".env").write_text(text)
    out = detect_declarations(tmp_path)
    found = [(d["source"], d["line"], d["name"]) for d in out["declaration_sites"]]
    # In the shell a backslash is literal inside single quotes; .env parsers let it escape the quote.
    assert [(line, name) for source, line, name in found if source == ".envrc"] == [
        (1, "A"), (3, "B"), (4, "C"), (6, "AFTER")]
    assert [(line, name) for source, line, name in found if source == ".env"] == [(1, "A"), (6, "AFTER")]


def test_envrc_assignments_are_declared_without_values_and_without_running_it(tmp_path):
    from aletheore.scanner.config_declarations import detect_declarations

    (tmp_path / ".envrc").write_text(
        "# export COMMENTED=no\n"
        "use nix\n"
        "export API_URL=https://secret-value.example\n"
        "  export TOKEN=\"$(touch ran)\"\n"
        "PATH_add bin\n"
        "export ALREADY_SET\n"
    )
    out = detect_declarations(tmp_path)
    assert [(d["name"], d["source"], d["line"], d["format"]) for d in out["declaration_sites"]] == [
        ("API_URL", ".envrc", 3, "envrc"), ("TOKEN", ".envrc", 4, "envrc")]
    assert "secret-value" not in str(out) and "touch" not in str(out)
    assert not (tmp_path / "ran").exists()


def test_malformed_envrc_is_not_an_error(tmp_path):
    from aletheore.scanner.config_declarations import detect_declarations

    (tmp_path / ".envrc").write_bytes(b"\xff\xfe\x00 export =\nif [ \n")
    (tmp_path / ".env").write_text("OTHER=1\n")
    assert [d["name"] for d in detect_declarations(tmp_path)["declaration_sites"]] == ["OTHER"]
