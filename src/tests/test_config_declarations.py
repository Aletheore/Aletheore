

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
