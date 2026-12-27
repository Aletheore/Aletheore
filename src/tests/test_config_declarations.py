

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
