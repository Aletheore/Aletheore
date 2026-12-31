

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
