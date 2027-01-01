from aletheore.static_analysis.vendored_code_scanner import check_vendored_code


def test_flags_large_vendor_source_and_named_minified_bundle(tmp_path):
    vendor = tmp_path / "third_party" / "lib"
    vendor.mkdir(parents=True)
    (vendor / "lib.rs").write_text("// external source\n" + "x" * (256 * 1024))
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.min.js").write_text("x" * (256 * 1024))

    findings = check_vendored_code(tmp_path)["findings"]

    assert {item["path"] for item in findings} == {
        "third_party/lib/lib.rs", "assets/app.min.js",
    }
    assert all(item["hint"] is True for item in findings)
    assert all(item["rule_id"] == "large-vendored-or-minified-code" for item in findings)


def test_ignores_small_vendor_files_and_large_ordinary_source(tmp_path):
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    (vendor / "small.py").write_text("# third party\n")
    (tmp_path / "main.py").write_text("x" * (256 * 1024))

    assert check_vendored_code(tmp_path)["findings"] == []


def test_respects_configured_ignored_paths_and_symlinks(tmp_path):
    ignored = tmp_path / "generated"
    ignored.mkdir()
    (ignored / "app.min.js").write_text("x" * (256 * 1024))
    (tmp_path / ".aletheore.json").write_text('{"ignored_paths":["generated/**"]}')
    target = tmp_path / "target.js"
    target.write_text("x" * (256 * 1024))
    (tmp_path / "linked.min.js").symlink_to(target)

    assert check_vendored_code(tmp_path)["findings"] == []
