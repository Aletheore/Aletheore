from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.internationalization_scanner import (
    _LOOKUP_PATTERNS,
    check_internationalization,
)


def test_reports_used_key_missing_from_one_locale(tmp_path):
    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "en.json").write_text('{"welcome":"Welcome","account.title":"Account"}')
    (tmp_path / "locales" / "fr.json").write_text('{"welcome":"Bienvenue"}')
    (tmp_path / "app.py").write_text('title = gettext("account.title")\n')

    findings = check_internationalization(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["rule_id"] == "translation-key-missing-locale"
    assert findings[0]["path"] == "app.py"
    assert findings[0]["line"] == 1
    assert "fr" in findings[0]["message"]
    assert findings[0]["hint"] is True


def test_does_not_compare_unrelated_catalog_groups(tmp_path):
    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "en.json").write_text('{"home.title":"Home"}')
    (tmp_path / "locales" / "fr.json").write_text('{"home.title":"Accueil"}')
    (tmp_path / "locales" / "validation.en.json").write_text('{"required":"Required"}')
    (tmp_path / "locales" / "validation.fr.json").write_text('{}')
    (tmp_path / "app.py").write_text('title = gettext("home.title")\n')

    assert check_internationalization(tmp_path)["findings"] == []


def test_matches_locale_suffix_properties_files_without_a_locale_directory(tmp_path):
    (tmp_path / "messages_en.properties").write_text("save=Save\n")
    (tmp_path / "messages_fr.properties").write_text("save=Enregistrer\n")
    (tmp_path / "validation_en.properties").write_text("required=Required\n")
    (tmp_path / "validation_fr.properties").write_text("\n")
    (tmp_path / "app.java").write_text('messages.getString("required");\n')

    findings = check_internationalization(tmp_path)["findings"]

    assert len(findings) == 1
    assert "fr" in findings[0]["message"]


def test_ignores_unrecognized_catalog_paths_and_dynamic_keys(tmp_path):
    (tmp_path / "random.json").write_text('{"missing":"value"}')
    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "en.json").write_text('{"ready":"Ready"}')
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "restrict-computeclass-usage-vap.yaml").write_text(
        "not: a locale catalog\n"
    )
    (tmp_path / "app.js").write_text('t(dynamicKey); t("not-in-any-locale");\n')

    result = check_internationalization(tmp_path)
    assert result["findings"] == []
    assert result["tools_skipped"] == []


def test_lookup_extractors_cover_every_supported_source_language(tmp_path):
    extensions = {}
    for extension, (language, _grammar) in LANGUAGE_BY_EXTENSION.items():
        extensions.setdefault(language, extension)
    assert set(_LOOKUP_PATTERNS) == set(extensions)
    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "en.json").write_text(
        '{"common.pending":"Pending","common_pending":"Pending"}'
    )
    (tmp_path / "locales" / "fr.json").write_text('{}')
    snippets = {
        "python": 'gettext("common.pending")',
        "javascript": 't("common.pending")',
        "typescript": 'i18n.t("common.pending")',
        "go": 'i18n.T("common.pending")',
        "rust": 'tr!("common.pending")',
        "java": 'getString("common.pending")',
        "kotlin": 'getString(R.string.common_pending)',
        "ruby": 'I18n.t("common.pending")',
        "php": '__("common.pending")',
        "c": 'gettext("common.pending")',
        "cpp": 'dgettext("common.pending")',
        "csharp": 'Localizer["common.pending"]',
        "swift": 'NSLocalizedString("common.pending", comment: "")',
    }
    for language, extension in extensions.items():
        (tmp_path / f"source.{extension}").write_text(snippets[language] + "\n")

    result = check_internationalization(tmp_path)

    assert len(result["findings"]) == len(extensions)
    assert {finding["path"] for finding in result["findings"]} == {
        f"source.{extension}" for extension in extensions.values()
    }


def test_malformed_or_deep_locale_catalog_is_reported_as_skipped(tmp_path):
    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "en.json").write_text('{"broken": [}')
    result = check_internationalization(tmp_path)
    assert result["findings"] == []
    assert any("invalid JSON" in reason for reason in result["tools_skipped"])


def test_reports_directory_inventory_cap(tmp_path, monkeypatch):
    import aletheore.static_analysis.internationalization_scanner as scanner

    (tmp_path / "one").mkdir()
    (tmp_path / "one" / "two").mkdir()
    monkeypatch.setattr(scanner, "_MAX_DIRECTORIES", 1)

    result = check_internationalization(tmp_path)

    assert any("directory cap" in reason for reason in result["tools_skipped"])


def test_alias_expansion_is_memoized_and_recursive_yaml_is_skipped(tmp_path):
    (tmp_path / "locales").mkdir()
    aliases = 'base: &base {ready: "Ready"}\n'
    previous = "base"
    for index in range(18):
        name = f"level{index}"
        aliases += f"{name}: &{name} [*{previous}, *{previous}]\n"
        previous = name
    (tmp_path / "locales" / "en.yaml").write_text(aliases)
    (tmp_path / "locales" / "fr.yaml").write_text(
        'ready: "Prêt"\n'
    )
    recursive = tmp_path / "locales" / "es.yaml"
    recursive.write_text('loop: &loop {value: "x", again: *loop}\n')

    result = check_internationalization(tmp_path)

    assert result["findings"] == []
    assert any("recursive alias" in reason for reason in result["tools_skipped"])


def test_hint_is_registered_in_static_analysis_and_gets_a_content_fingerprint(tmp_path, monkeypatch):
    import aletheore.static_analysis as static_analysis

    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "en.json").write_text('{"title":"Title"}')
    (tmp_path / "locales" / "fr.json").write_text('{}')
    (tmp_path / "app.py").write_text('title = gettext("title")\n')
    assert "internationalization" in {name for name, _scanner in static_analysis._SCANNERS}

    monkeypatch.setattr(
        static_analysis, "_SCANNERS", (("internationalization", check_internationalization),)
    )
    monkeypatch.setattr(static_analysis, "_OPTIONAL_SCANNERS", ())
    monkeypatch.setattr(
        static_analysis, "check_sonarqube",
        lambda *_args, **_kwargs: {"checked": False, "reason": "disabled", "findings": []},
    )

    result = static_analysis.check_static_analysis(tmp_path)

    assert "internationalization" in result["tools_run"]
    assert result["findings"][0]["rule_id"] == "translation-key-missing-locale"
    assert result["findings"][0]["content_fingerprint"]


def test_translation_scan_streams_source_beyond_previous_per_file_cap(tmp_path, monkeypatch):
    locales = tmp_path / "locales"
    locales.mkdir()
    (locales / "en.json").write_text('{"late.title":"Title"}', encoding="utf-8")
    (locales / "fr.json").write_text("{}", encoding="utf-8")
    source = tmp_path / "app.py"
    source.write_text(
        "# " + ("large translation source padding " * 20_000) + "\n"
        + 'title = gettext("late.title")\n',
        encoding="utf-8",
    )
    assert source.stat().st_size > 256_000

    def reject_whole_file_read(_path):
        raise AssertionError("translation scanner must stream source instead of copying the full file")

    monkeypatch.setattr(type(source), "read_text", reject_whole_file_read)

    result = check_internationalization(tmp_path)

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "translation-key-missing-locale"
    ]
    assert result["tools_skipped"] == []


def test_translation_scan_finds_lookup_across_stream_chunk_boundary(tmp_path):
    locales = tmp_path / "locales"
    locales.mkdir()
    (locales / "en.json").write_text('{"late.title":"Title"}', encoding="utf-8")
    (locales / "fr.json").write_text("{}", encoding="utf-8")
    source = tmp_path / "app.js"
    padding_length = 64 * 1024 - 20
    source.write_text("x=1;" * (padding_length // 4) + 't("late.title");\n', encoding="utf-8")

    findings = check_internationalization(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["path"] == "app.js"
    assert findings[0]["line"] == 1


def test_invalid_utf8_discards_partial_lookups_from_that_file(tmp_path):
    locales = tmp_path / "locales"
    locales.mkdir()
    (locales / "en.json").write_text('{"partial.key":"Present"}', encoding="utf-8")
    (locales / "fr.json").write_text("{}", encoding="utf-8")
    source = tmp_path / "app.py"
    source.write_bytes(
        b'title = gettext("partial.key")\n'
        + b"#" + b"x" * (64 * 1024) + b"\n"
        + bytes([0xFF])
    )

    result = check_internationalization(tmp_path)

    assert result["findings"] == []
    assert any("app.py: could not read UTF-8 text" in reason for reason in result["tools_skipped"])
