"""Parser bombs and size evasion for every supported language, scanned end to end.

Each hostile file must end up analyzed or explicitly reported as skipped, the scan must stay bounded, and a secret
planted beside the hostile content must still be found.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from aletheore.evidence import scan_repository

SECRET = 'ghp_' + 'b' * 36

# (extension, deep-nesting source, normal source)
_LANGUAGES = {
    "c": ("c", "int x = @@;\n", "int main(void){ return 0; }\n"),
    "cpp": ("cpp", "int x = @@;\n", "int main(){ return 0; }\n"),
    "csharp": ("cs", "class A { int x = @@; }\n", "class A { }\n"),
    "go": ("go", "package main\nvar x = @@\n", "package main\nfunc main(){}\n"),
    "java": ("java", "class A { int x = @@; }\n", "class A { }\n"),
    "javascript": ("js", "var x = @@;\n", "var x = 1;\n"),
    "kotlin": ("kt", "val x = @@\n", "val x = 1\n"),
    "php": ("php", "<?php $x = @@;\n", "<?php $x = 1;\n"),
    "python": ("py", "x = @@\n", "x = 1\n"),
    "ruby": ("rb", "x = @@\n", "x = 1\n"),
    "rust": ("rs", "fn main() { let x = @@; }\n", "fn main() {}\n"),
    "swift": ("swift", "let x = @@\n", "let x = 1\n"),
    "typescript": ("ts", "const x = @@;\n", "const x: number = 1;\n"),
}


def _build(root: Path) -> list[str]:
    expected = []
    for language, (ext, template, plain) in _LANGUAGES.items():
        folder = root / language
        folder.mkdir()
        depth = 20_000
        (folder / f"deep.{ext}").write_text(template.replace('@@', "(" * depth + "0" + ")" * depth), encoding="utf-8")
        (folder / f"bracket.{ext}").write_text(template.replace('@@', "[" * depth + "0" + "]" * depth), encoding="utf-8")
        (folder / f"longline.{ext}").write_text(plain.rstrip("\n") + " /* " + "x" * 3_000_000 + " */\n", encoding="utf-8")
        (folder / f"badbytes.{ext}").write_bytes(b"\xff\xfe\xfd" + plain.encode() + b"\x00\xc3\x28\n")
        (folder / f"leaky.{ext}").write_text(f'{plain}// token {SECRET}\n', encoding="utf-8")
        (folder / f"many.{ext}").write_text(plain * 8_000, encoding="utf-8")
        expected += [f"{language}/{name}.{ext}" for name in ("deep", "bracket", "longline", "badbytes", "many")]
    return expected


@pytest.mark.timeout(900) if hasattr(pytest.mark, "timeout") else (lambda f: f)
def test_every_language_survives_parser_bombs_and_size_evasion(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    expected = _build(root)
    started = time.time()
    result = scan_repository(root, check_vulnerabilities=False, scan_git_history=False, check_licenses=False, map_endpoints=False,
                             map_schema=False, check_static_analysis=False, analyze_architecture=False, check_hotspots=False)
    assert time.time() - started < 900
    repository = result["repository"]
    represented = {m["path"] for m in repository.get("modules") or []} | {
        u["path"] for u in repository.get("unparseable_files") or [] if isinstance(u, dict)
    } | {u["path"] for u in repository.get("unreadable_files") or [] if isinstance(u, dict)}
    missing = [path for path in expected if path not in represented]
    assert not missing, f"hostile files vanished from the evidence without a skip reason: {missing}"
    leaked = {f["path"] for f in result["security"]["secrets"]["findings"]}
    for language, (ext, _, _) in _LANGUAGES.items():
        assert f"{language}/leaky.{ext}" in leaked, f"secret beside hostile content was missed in {language}"
