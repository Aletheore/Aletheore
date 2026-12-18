"""Short deterministic mutation fuzzing across every parsed source language."""

from __future__ import annotations

import random
import string
from pathlib import Path

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION, build_module_graph


_SEEDS = {
    "python": b"def fuzz(value):\n    return value + 1\n",
    "javascript": b"function fuzz(value) { return value + 1; }\n",
    "typescript": b"function fuzz(value: number): number { return value + 1; }\n",
    "go": b"package fuzz\nfunc fuzz(value int) int { return value + 1 }\n",
    "rust": b"fn fuzz(value: i32) -> i32 { value + 1 }\n",
    "java": b"class Fuzz { int fuzz(int value) { return value + 1; } }\n",
    "kotlin": b"fun fuzz(value: Int): Int { return value + 1 }\n",
    "ruby": b"def fuzz(value)\n  value + 1\nend\n",
    "php": b"<?php function fuzz($value) { return $value + 1; }\n",
    "c": b"int fuzz(int value) { return value + 1; }\n",
    "cpp": b"int fuzz(int value) { return value + 1; }\n",
    "csharp": b"class Fuzz { int Fuzz(int value) { return value + 1; } }\n",
    "swift": b"func fuzz(_ value: Int) -> Int { return value + 1 }\n",
}
_EXTENSION_BY_LANGUAGE = {
    "python": ".py",
    "javascript": ".js",
    "typescript": ".ts",
    "go": ".go",
    "rust": ".rs",
    "java": ".java",
    "kotlin": ".kt",
    "ruby": ".rb",
    "php": ".php",
    "c": ".c",
    "cpp": ".cpp",
    "csharp": ".cs",
    "swift": ".swift",
}
_INSERTION_BYTES = string.ascii_letters.encode() + b"_{}[]();,:.+-*/\n\t\"' "


def _mutate(seed: bytes, rng: random.Random) -> bytes:
    """Apply a small reproducible structural edit without growing inputs unboundedly."""
    output = bytearray(seed)
    for _ in range(rng.randint(1, 4)):
        operation = rng.choice(("insert", "delete", "replace", "duplicate"))
        offset = rng.randrange(len(output) + 1)
        if operation == "insert":
            output[offset:offset] = bytes([rng.choice(_INSERTION_BYTES)])
        elif operation == "delete" and output:
            del output[min(offset, len(output) - 1)]
        elif operation == "replace" and output:
            output[min(offset, len(output) - 1)] = rng.choice(_INSERTION_BYTES)
        elif operation == "duplicate" and output:
            start = min(offset, len(output) - 1)
            end = min(len(output), start + rng.randint(1, 8))
            output[offset:offset] = output[start:end]
    return bytes(output[:2048])


def test_short_mutation_fuzz_run_survives_for_every_supported_language(tmp_path, monkeypatch):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert supported == set(_SEEDS) == set(_EXTENSION_BY_LANGUAGE)
    monkeypatch.setenv("ALETHEORE_DISABLE_PARALLEL_PARSE", "1")

    repo = tmp_path / "mutated-repo"
    repo.mkdir()
    rng = random.Random(0xA17E)
    expected_paths = set()
    for language in sorted(supported):
        extension = _EXTENSION_BY_LANGUAGE[language]
        for case_number in range(16):
            path = f"{language}/case-{case_number:02d}{extension}"
            expected_paths.add(path)
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_bytes(_mutate(_SEEDS[language], rng))

    modules, _edges, unparseable = build_module_graph(repo)
    observed_paths = {module["path"] for module in modules}
    observed_paths.update(item["path"] for item in unparseable)
    assert expected_paths <= observed_paths

