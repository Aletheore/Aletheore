from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis.feature_flag_scanner import check_feature_flag_drift


_FEATURE_CALLS = [
    ("python", ".py", 'feature_enabled("dark-mode")\n'),
    ("javascript", ".js", 'featureEnabled("dark-mode");\n'),
    ("typescript", ".ts", 'featureEnabled("dark-mode");\n'),
    ("go", ".go", 'package p\nfunc f(){ FeatureEnabled("dark-mode") }\n'),
    ("rust", ".rs", 'fn f(){ feature_enabled("dark-mode"); }\n'),
    ("java", ".java", 'class F { void f(){ featureEnabled("dark-mode"); } }\n'),
    ("kotlin", ".kt", 'fun f(){ featureEnabled("dark-mode") }\n'),
    ("ruby", ".rb", 'feature_enabled("dark-mode")\n'),
    ("php", ".php", '<?php feature_enabled("dark-mode");\n'),
    ("c", ".c", 'void f(){ feature_enabled("dark-mode"); }\n'),
    ("cpp", ".cpp", 'void f(){ feature_enabled("dark-mode"); }\n'),
    ("csharp", ".cs", 'class F { void f(){ FeatureEnabled("dark-mode"); } }\n'),
    ("swift", ".swift", 'func f(){ featureEnabled("dark-mode") }\n'),
]


def test_recognizes_feature_uses_in_every_supported_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    (tmp_path / "feature-flags.yaml").write_text("dark-mode: true\n")
    for language, extension, source in _FEATURE_CALLS:
        assert language in supported
        (tmp_path / f"client{extension}").write_text(source)

    result = check_feature_flag_drift(tmp_path)

    assert result["findings"] == []


def test_reports_undefined_uses_and_unused_local_definitions(tmp_path):
    (tmp_path / "feature-flags.json").write_text('{"dark-mode": true, "retired": false}')
    (tmp_path / "client.py").write_text(
        'feature_enabled("dark-mode")\nfeature_enabled("missing-flag")\n'
    )

    findings = check_feature_flag_drift(tmp_path)["findings"]

    assert {finding["rule_id"] for finding in findings} == {
        "feature-flag-used-but-not-defined",
        "feature-flag-defined-but-unused",
    }
    assert {finding["message"] for finding in findings} == {
        "Feature flag 'missing-flag' is read here but no matching local definition was found.",
        "Feature flag 'retired' is defined locally but no literal use was found.",
    }


def test_identifies_constant_style_flag_definitions(tmp_path):
    (tmp_path / "flags.py").write_text("FEATURE_DARK_MODE = True\n")
    (tmp_path / "client.py").write_text("if FEATURE_DARK_MODE:\n    enable()\n")

    assert check_feature_flag_drift(tmp_path)["findings"] == []


def test_supports_a_nested_flags_configuration_section(tmp_path):
    (tmp_path / "features.yaml").write_text(
        "featureFlags:\n  dark-mode:\n    enabled: true\n"
    )
    (tmp_path / "client.py").write_text('feature_enabled("dark-mode")\n')

    assert check_feature_flag_drift(tmp_path)["findings"] == []


def test_scans_nested_project_directories(tmp_path):
    nested = tmp_path / "src" / "api"
    nested.mkdir(parents=True)
    (nested / "flags.py").write_text('feature_enabled("missing")\n')

    result = check_feature_flag_drift(tmp_path)

    assert result["findings"][0]["path"] == "src/api/flags.py"


def test_scans_source_larger_than_previous_feature_flag_file_cap(tmp_path):
    path = tmp_path / "client.py"
    path.write_text(
        "# large source padding\n" * 20_000
        + 'feature_enabled("large-source-flag")\n',
        encoding="utf-8",
    )
    assert path.stat().st_size > 256_000

    result = check_feature_flag_drift(tmp_path)

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "feature-flag-used-but-not-defined"
    ]
    assert result["tools_skipped"] == []
