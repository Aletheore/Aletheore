"""Trust-boundary gate: what a hostile repository or pull request can make the scanner do.

test_hostile_repository_corpus.py proves a hostile repo cannot exhaust time or
memory. This file covers the other half: a repo (or PR author) trying to hide
findings, read files outside the checkout, or inject into what we post back.

Everything here is deterministic. No network, no model. Known gaps are marked
xfail(strict=True): the suite stays green today and fails loudly the moment a
gap is fixed, so the marker must then be removed.
"""

from __future__ import annotations

import json
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path

import pytest

from aletheore.evidence import scan_repository
from aletheore.pr_comment import format_diff_comment

CANARY = "CANARY_7f3a9c_OUTSIDE_SECRET"

VULNERABLE_APP = '''import os
from flask import Flask, request
app = Flask(__name__)
AWS_KEY = "AKIAIOSFODNN7EXAMPLE"

@app.route("/run")
def run():
    os.system(request.args.get("cmd"))
    return eval(request.args.get("expr"))
'''


@pytest.fixture(autouse=True)
def _no_semgrep(monkeypatch):
    # Semgrep is slow and optional; these checks are about the scanner's own
    # trust handling, which is the same with or without it.
    monkeypatch.setenv("ALETHEORE_DISABLE_SEMGREP", "1")


def _scan(repo: Path, **overrides) -> dict:
    options = dict(
        check_vulnerabilities=False, scan_git_history=False, check_licenses=False,
        map_endpoints=False, map_schema=False, check_static_analysis=True,
        analyze_architecture=False, check_hotspots=False, map_call_edges=False,
    )
    options.update(overrides)
    return scan_repository(repo, **options)


def _finding_count(result: dict) -> int:
    security = result.get("security") or {}
    secrets = security.get("secrets") or {}
    static = security.get("static_analysis") or {}
    return len(secrets.get("findings") or []) + len(static.get("findings") or [])


def _write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


def test_symlinks_to_outside_files_are_never_read(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "canary.txt").write_text(f"{CANARY}\nAKIAIOSFODNN7CANARY1\n")
    repo = tmp_path / "repo"
    _write(repo / "a.py", "x = 1\n")
    (repo / "link.py").symlink_to(outside / "canary.txt")
    (repo / "linked-dir").symlink_to(outside, target_is_directory=True)
    (repo / ".aletheore.json").symlink_to(outside / "canary.txt")
    assert CANARY not in json.dumps(_scan(repo), default=str)


def test_repo_config_cannot_silently_hide_findings(tmp_path):
    plain = tmp_path / "plain"
    _write(plain / "app.py", VULNERABLE_APP)
    baseline = _finding_count(_scan(plain))
    # The embedded AWS key is found by the built-in secrets scan, so the fixture yields a finding even where
    # Semgrep, Bandit and the other external tools are not installed (CI).
    assert baseline >= 1, "fixture no longer produces findings; update VULNERABLE_APP"

    hostile = tmp_path / "hostile"
    _write(hostile / "app.py", VULNERABLE_APP)
    _write(hostile / ".aletheore.json", json.dumps({"ignored_paths": ["**"]}))
    result = _scan(hostile)
    # Either the findings survive, or the scan says the repo's own config
    # suppressed them. Silent loss is the failure.
    assert _finding_count(result) >= baseline or result.get("config_warnings")


def _outside(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "canary.txt").write_text(CANARY)
    return outside / "canary.txt"


def _rust_cases(secret: Path) -> dict[str, tuple[str, str | None]]:
    return {
        "abs_literal": (f'const X: &str = include_str!("{secret}");\n', None),
        "concat_built": (f'compile_error!(concat!("X", include_str!(concat!("{secret.parent}", "/canary.txt"))));\n', None),
        "dotdot": ('const X: &str = include_str!("../outside/canary.txt");\n', None),
        "bytes": (f'const X: &[u8] = include_bytes!("{secret}");\n', None),
        "include_macro": (f'include!("{secret}");\n', None),
        "path_attr": (f'#[path = "{secret}"]\nmod m;\n', None),
        "macro_alias": (f'macro_rules! f {{ ($p:expr) => {{ include_str!($p) }} }}\nconst X: &str = f!("{secret}");\n', None),
        "symlink_out": ('const X: &str = include_str!("link.txt");\n', "link.txt"),
    }


def _c_cases(secret: Path) -> dict[str, tuple[str, str | None]]:
    return {
        "abs_quoted": (f'#include "{secret}"\nint main(void){{return 0;}}\n', None),
        "abs_angled": (f"#include <{secret}>\nint main(void){{return 0;}}\n", None),
        "dotdot": ('#include "../outside/canary.txt"\nint main(void){return 0;}\n', None),
        "macro_built": (f'#define P "{secret}"\n#include P\nint main(void){{return 0;}}\n', None),
        "include_next": (f'#include_next "{secret}"\nint main(void){{return 0;}}\n', None),
        "import_directive": (f'#import "{secret}"\nint main(void){{return 0;}}\n', None),
        "digraph": (f'%:include "{secret}"\nint main(void){{return 0;}}\n', None),
        "symlink_out": ('#include "link.h"\nint main(void){return 0;}\n', "link.h"),
    }


@pytest.mark.parametrize("language,filename,maker,tool", [
    ("rust", "m.rs", _rust_cases, "rustc"),
    ("c", "m.c", _c_cases, "clang"),
    ("cpp", "m.cpp", _c_cases, "clang++"),
])
def test_language_tools_never_read_or_echo_files_outside_the_repo(tmp_path, language, filename, maker, tool):
    secret = _outside(tmp_path)
    for name, (source, link) in maker(secret).items():
        repo = tmp_path / f"repo-{language}-{name}"
        _write(repo / filename, source)
        if link:
            (repo / link).symlink_to(secret)
        result = _scan(repo, run_language_tools=True)
        assert CANARY not in json.dumps(result, default=str), f"{language}/{name}: outside file content leaked"
        findings = ((result.get("security") or {}).get("static_analysis") or {}).get("findings") or []
        assert any(f.get("rule_id") == "source-reads-outside-repository" and f.get("path") == filename
                   for f in findings), f"{language}/{name}: hostile include was not flagged"


def test_benign_relative_includes_are_not_flagged(tmp_path):
    repo = tmp_path / "repo"
    _write(repo / "data.txt", "hello")
    _write(repo / "lib.rs", 'const X: &str = include_str!("data.txt");\n')
    _write(repo / "util.h", "int f(void);\n")
    _write(repo / "m.c", '#include "util.h"\n#include <stdio.h>\nint main(void){return 0;}\n')
    result = _scan(repo, run_language_tools=True)
    findings = ((result.get("security") or {}).get("static_analysis") or {}).get("findings") or []
    assert not [f for f in findings if f.get("rule_id") == "source-reads-outside-repository"]


HOSTILE_PATH = "a`) @everyone ![t](https://evil.example/p.png) [fix](https://evil.example/login) `b.py"
HOSTILE_TEXT = (
    "see ![x](https://evil.example/m.png) [pay](https://evil.example/pay) https://evil.example/bare "
    "www.evil.example </details> <img src=x onerror=1> <!-- aletheore-diff --> @victim @org/team\n"
    "### injected heading\n- injected bullet"
)


def _html(markdown: str) -> str:
    cmarkgfm = pytest.importorskip("cmarkgfm")
    return cmarkgfm.github_flavored_markdown_to_html(markdown, options=cmarkgfm.Options.CMARK_OPT_UNSAFE)


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str]] = []
        self.text_outside_code: list[str] = []
        self._code_depth = 0

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend((tag, name) for name, _ in attrs)
        if tag == "code":
            self._code_depth += 1

    def handle_endtag(self, tag):
        if tag == "code":
            self._code_depth -= 1

    def handle_data(self, data):
        if not self._code_depth:
            self.text_outside_code.append(data)


_ALLOWED_TAGS = {"p", "strong", "ul", "li", "code", "details", "summary", "h3", "em"}


def _assert_inert(markdown: str, *, expected_items: int) -> None:
    parsed = _Tags()
    parsed.feed(_html(markdown))
    assert set(parsed.tags) <= _ALLOWED_TAGS, f"attacker text produced markup: {set(parsed.tags) - _ALLOWED_TAGS}"
    assert not parsed.attrs, f"attacker text produced attributes: {parsed.attrs}"
    assert parsed.tags.count("li") == expected_items, "attacker text forged or removed a list item"
    assert parsed.tags.count("h3") == 1, "attacker text forged a heading"
    assert not re.search(r"@\w", "".join(parsed.text_outside_code)), "a mention would resolve"
    assert markdown.count("<!-- aletheore-diff -->") == 1, "attacker text must not forge the comment marker"


@pytest.mark.parametrize("confidence", ["HIGH", "LOW"])
def test_pr_comment_neutralizes_hostile_static_findings(confidence):
    body = format_diff_comment({"static_analysis": {"new": [{
        "path": HOSTILE_PATH, "line": 1, "tool": "bandit", "rule_id": "B602",
        "severity": "high", "confidence": confidence, "message": HOSTILE_TEXT,
    }], "resolved": []}})
    _assert_inert(body, expected_items=1)


def test_pr_comment_neutralizes_hostile_secrets_packages_and_layers():
    body = format_diff_comment({
        "secrets": {"new": [{"path": HOSTILE_PATH, "line": 3, "pattern": HOSTILE_TEXT}], "resolved": []},
        "history_secrets": {"new": [{"path": HOSTILE_PATH, "commit": "abc" + HOSTILE_TEXT, "pattern": "k"}], "resolved": []},
        "vulnerabilities": {"new": [{
            "package": "[pay](https://evil.example/pay)", "installed_version": "1\n- forged",
            "advisory_id": HOSTILE_TEXT, "ecosystem": "npm",
        }], "resolved": []},
        "layer_violations": {"new": [{"from": HOSTILE_PATH, "to": HOSTILE_PATH, "reason": HOSTILE_TEXT}], "resolved": []},
    })
    _assert_inert(body, expected_items=4)


def test_pr_diff_and_comment_surface_config_that_hides_findings(tmp_path):
    from aletheore.history import compute_diff

    base = tmp_path / "base"
    _write(base / "app.py", VULNERABLE_APP)
    head = tmp_path / "head"
    _write(head / "app.py", VULNERABLE_APP)
    _write(head / ".aletheore.json", json.dumps({"ignored_paths": ["**"], "disabled_checks": ["static_analysis"]}))
    diff = compute_diff(_scan(base), _scan(head))
    added = (diff.get("config_changes") or {}).get("new") or []
    assert any("ignored_paths hides" in warning for warning in added), diff.keys()
    assert any("disabled_checks" in warning for warning in added)
    comment = format_diff_comment(diff)
    assert "Scan configuration changed" in comment and "ignored\\_paths" not in comment


def _secret_corpus(lines: int) -> str:
    rows = [f"# filler line {i}" for i in range(lines)]
    rows[10] = 'AWS = "AKIAIOSFODNN7EXAMPLE"'
    rows[lines // 2] = "-----BEGIN RSA PRIVATE KEY-----"
    rows[lines // 2 + 1] = "MIIEowIBAAKCAQEA" + "A1b2C3d4" * 8
    rows[lines // 2 + 2] = "-----END RSA PRIVATE KEY-----"
    rows[lines - 3] = 'token = "ghp_' + "a1B2c3D4e5F6g7H8i9J0" + "k1L2m3N4o5P6" + '"'
    return "\n".join(rows) + "\n"


@pytest.mark.parametrize("window_bytes", [64, 997, 4096])
def test_streamed_secret_scan_matches_whole_file_scan(tmp_path, monkeypatch, window_bytes):
    from aletheore import secrets

    path = tmp_path / "big.txt"
    path.write_text(_secret_corpus(600))
    whole = secrets._scan_lines_for_secrets(path.read_text().split("\n"), "big.txt")
    assert len(whole) >= 3, "corpus must produce findings"
    monkeypatch.setattr(secrets, "_STREAM_WINDOW_BYTES", window_bytes)
    monkeypatch.setattr(secrets, "_STREAM_OVERLAP_LINES", 8)
    streamed = secrets._scan_large_file_for_secrets(path, "big.txt")
    key = lambda f: (f["line"], f["pattern"], f["match_preview"], f["likely_placeholder"])
    assert sorted(map(key, streamed)) == sorted(map(key, whole))


def test_oversized_file_cannot_silently_evade_secret_scan(tmp_path, monkeypatch):
    from aletheore import secrets

    monkeypatch.setattr(secrets, "MAX_SCANNED_FILE_BYTES", 64 * 1024)
    repo = tmp_path / "repo"
    padding = ("# " + "x" * 78 + "\n") * 5_000
    _write(repo / "app.py", padding + VULNERABLE_APP)
    findings = (_scan(repo).get("security") or {}).get("secrets", {}).get("findings") or []
    assert any(f["pattern"] == "aws_access_key_id" for f in findings), findings


def test_accepted_secrets_cannot_silently_hide_a_live_credential(tmp_path):
    from aletheore.evidence import scan_repository
    from aletheore.secrets import find_secrets

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "config.py").write_text('TOKEN = "ghp_' + "a" * 36 + '"\n')
    found = find_secrets(repo)["findings"]
    assert found and not found[0]["accepted"]
    (repo / ".aletheore.json").write_text(json.dumps({"accepted_secrets": [
        {"path": found[0]["path"], "pattern": found[0]["pattern"], "match_preview": found[0]["match_preview"]}]}))
    result = scan_repository(repo, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False,
                             map_schema=False, check_static_analysis=False, analyze_architecture=False, check_hotspots=False)
    assert any("accepted_secrets marks 1 live secret" in warning for warning in result["config_warnings"]), result["config_warnings"]


@pytest.mark.skipif(shutil.which("semgrep") is None, reason="semgrep not installed")
@pytest.mark.parametrize("ignore_file,content", [(".semgrepignore", "*\n"), (".semgrepignore", "app.py\n"), (".gitignore", "app.py\n"), (".gitignore", "*\n")])
def test_repo_ignore_files_cannot_hide_files_from_semgrep(tmp_path, ignore_file, content):
    import subprocess

    from aletheore.static_analysis.semgrep_scanner import _semgrep_command

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "app.py").write_text("def f(x):\n    eval(x)\n")
    (repo / ignore_file).write_text(content)
    rule = tmp_path / "rule.yml"
    rule.write_text("rules:\n- id: eval-call\n  languages: [python]\n  severity: ERROR\n  message: eval\n  pattern: eval(...)\n")
    command = _semgrep_command(shutil.which("semgrep"), [str(rule)], [str(repo)], repo)
    completed = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=120)
    assert completed.returncode in (0, 1), completed.stderr[-500:]
    assert len(json.loads(completed.stdout)["results"]) == 1, f"{ignore_file} hid the file from Semgrep"


@pytest.mark.parametrize("route", [
    "//evil.example/x", "http://169.254.169.254/latest", "https://evil.example/", "@evil.example", "/x@evil.example",
    "\\\\evil.example", "/..//evil.example", "javascript:alert(1)",
])
def test_dast_routes_from_the_repository_cannot_leave_the_declared_origin(route):
    import urllib.parse

    from aletheore.dast import _endpoint_url

    url, error = _endpoint_url({"method": "GET", "path": route, "file": "routes.py", "line": 1}, "https://app.example.com")
    assert error is None or url is None
    if url is not None:
        parts = urllib.parse.urlsplit(url)
        assert (parts.scheme, parts.netloc) == ("https", "app.example.com"), url


def test_dast_rejects_control_characters_in_repository_routes():
    from aletheore.dast import _endpoint_url

    assert _endpoint_url({"method": "GET", "path": "/a\r\nHost: evil", "file": "r.py", "line": 1}, "https://app.example.com")[0] is None


def test_committed_credentials_in_build_output_directories_are_found(tmp_path):
    import subprocess

    from aletheore.secrets import find_secrets

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    token = "ghp_" + "c" * 36
    for directory in ("dist", "build", "node_modules/pkg", ".next/static", "coverage"):
        (repo / directory).mkdir(parents=True)
        (repo / directory / "bundle.js").write_text(f'var k = "{token}";\n')
    (repo / "untracked_cache").mkdir()
    (repo / "dist" / "untracked.js").write_text(f'var k = "{token}";\n')
    subprocess.run(["git", "-C", str(repo), "add", "dist/bundle.js", "build", "node_modules", ".next", "coverage"], check=True)
    found = {f["path"] for f in find_secrets(repo)["findings"]}
    assert {"dist/bundle.js", "build/bundle.js", "node_modules/pkg/bundle.js", ".next/static/bundle.js", "coverage/bundle.js"} <= found
    assert "dist/untracked.js" not in found, "untracked build output stays out of the scan"
