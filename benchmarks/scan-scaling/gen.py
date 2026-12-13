"""Synthetic multi-module repositories, one per language, for measuring how the module-graph build scales.

Each repo has `modules` modules of `FILES` files; every file imports `IMPORTS` files in other modules (a fixed,
seeded pattern). The shape is the one big multi-module builds have (many source roots, cross-module imports)."""
from __future__ import annotations

import random
from pathlib import Path

FILES = 5
IMPORTS = 8


def _targets(rng: random.Random, modules: int, i: int) -> list[tuple[int, int]]:
    if (modules - 1) * FILES < IMPORTS:
        raise ValueError(f"need at least {IMPORTS // FILES + 2} modules to pick {IMPORTS} distinct cross-module targets, got {modules}")
    out = []
    while len(out) < IMPORTS:
        k, j = rng.randrange(modules), rng.randrange(FILES)
        if k != i and (k, j) not in out:
            out.append((k, j))
    return out


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def python(root: Path, modules: int, rng: random.Random) -> None:
    for i in range(modules):
        for j in range(FILES):
            targets = _targets(rng, modules, i)
            body = "".join(f"from pkg{k}.mod{l} import f{l} as f{l}_{k}\n" for k, l in targets)
            calls = "".join(f"    total += f{l}_{k}()\n" for k, l in targets)
            _write(root / f"pkg{i}" / f"mod{j}.py", body + f"\ndef f{j}():\n    total = {j}\n{calls}    return total\n")
        _write(root / f"pkg{i}" / "__init__.py", "")


def _js(root: Path, modules: int, rng: random.Random, ext: str) -> None:
    for i in range(modules):
        for j in range(FILES):
            targets = _targets(rng, modules, i)
            body = "".join(f"import {{ f{l} as f{l}_{k} }} from '../m{k}/f{l}';\n" for k, l in targets)
            calls = "".join(f"  total += f{l}_{k}();\n" for k, l in targets)
            _write(root / "src" / f"m{i}" / f"f{j}.{ext}", body + f"export function f{j}() {{\n  let total = {j};\n{calls}  return total;\n}}\n")


def javascript(root: Path, modules: int, rng: random.Random) -> None:
    _write(root / "package.json", '{"name": "demo"}')
    _js(root, modules, rng, "js")


def typescript(root: Path, modules: int, rng: random.Random) -> None:
    _write(root / "package.json", '{"name": "demo"}')
    _write(root / "tsconfig.json", '{"compilerOptions": {}}')
    _js(root, modules, rng, "ts")


def go(root: Path, modules: int, rng: random.Random) -> None:
    _write(root / "go.mod", "module example.com/app\n\ngo 1.21\n")
    for i in range(modules):
        targets = _targets(rng, modules, i)
        imports = "".join(f'\t"example.com/app/pkg{k}"\n' for k in sorted({k for k, _ in targets}))
        for j in range(FILES):
            calls = "".join(f"\ttotal += pkg{k}.F{l}()\n" for k, l in targets)
            _write(root / f"pkg{i}" / f"f{j}.go", f"package pkg{i}\n\nimport (\n{imports})\n\nfunc F{j}() int {{\n\ttotal := {j}\n{calls}\treturn total\n}}\n")


def rust(root: Path, modules: int, rng: random.Random) -> None:
    _write(root / "Cargo.toml", '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n')
    lib = "".join(f"pub mod m{i};\n" for i in range(modules))
    _write(root / "src" / "lib.rs", lib)
    for i in range(modules):
        _write(root / "src" / f"m{i}" / "mod.rs", "".join(f"pub mod f{j};\n" for j in range(FILES)))
        for j in range(FILES):
            body = "".join(f"use crate::m{k}::f{l};\n" for k, l in _targets(rng, modules, i))
            _write(root / "src" / f"m{i}" / f"f{j}.rs", body + f"pub fn g{j}() -> i32 {{ {j} }}\n")


def _jvm(root: Path, modules: int, rng: random.Random, ext: str, semi: str) -> None:
    for i in range(modules):
        base = root / f"mod{i}" / "src" / "main" / ("java" if ext == "java" else "kotlin") / "org" / "demo" / f"m{i}"
        for j in range(FILES):
            targets = _targets(rng, modules, i)
            imports = "".join(f"import org.demo.m{k}.C{k}_{l}{semi}\n" for k, l in targets)
            if ext == "java":
                calls = "".join(f"        total += new C{k}_{l}().run();\n" for k, l in targets)
                cls = f"public class C{i}_{j} {{\n    public int run() {{\n        int total = {j};\n{calls}        return total;\n    }}\n}}"
            else:
                calls = "".join(f"        total += C{k}_{l}().run()\n" for k, l in targets)
                cls = f"class C{i}_{j} {{\n    fun run(): Int {{\n        var total = {j}\n{calls}        return total\n    }}\n}}"
            _write(base / f"C{i}_{j}.{ext}", f"package org.demo.m{i}{semi}\n\n{imports}\n{cls}\n")


def java(root: Path, modules: int, rng: random.Random) -> None:
    _jvm(root, modules, rng, "java", ";")


def kotlin(root: Path, modules: int, rng: random.Random) -> None:
    _jvm(root, modules, rng, "kt", "")


def ruby(root: Path, modules: int, rng: random.Random) -> None:
    for i in range(modules):
        for j in range(FILES):
            body = "".join(f"require_relative '../m{k}/f{l}'\n" for k, l in _targets(rng, modules, i))
            _write(root / "lib" / f"m{i}" / f"f{j}.rb", body + f"\nclass C{i}_{j}\nend\n")


def php(root: Path, modules: int, rng: random.Random) -> None:
    _write(root / "composer.json", '{"autoload": {"psr-4": {"App\\\\": "src/"}}}')
    for i in range(modules):
        for j in range(FILES):
            uses = "".join(f"use App\\M{k}\\C{k}_{l};\n" for k, l in _targets(rng, modules, i))
            _write(root / "src" / f"M{i}" / f"C{i}_{j}.php", f"<?php\nnamespace App\\M{i};\n\n{uses}\nclass C{i}_{j} {{}}\n")


def csharp(root: Path, modules: int, rng: random.Random) -> None:
    _write(root / "Demo.csproj", '<Project Sdk="Microsoft.NET.Sdk"></Project>')  # root namespace Demo; folders mirror namespaces
    for i in range(modules):
        for j in range(FILES):
            targets = _targets(rng, modules, i)
            usings = "".join(f"using Demo.M{k};\n" for k, _ in targets)
            fields = "".join(f"        private C{k}_{l} dep{n};\n" for n, (k, l) in enumerate(targets))
            _write(root / f"M{i}" / f"C{i}_{j}.cs", f"{usings}\nnamespace Demo.M{i}\n{{\n    public class C{i}_{j}\n    {{\n{fields}    }}\n}}\n")


def swift(root: Path, modules: int, rng: random.Random) -> None:
    deps = {i: sorted({k for k, _ in _targets(rng, modules, i)}) for i in range(modules)}
    targets = ",\n".join(
        f'        .target(name: "M{i}", dependencies: [{", ".join(chr(34) + "M" + str(k) + chr(34) for k in deps[i])}])'
        for i in range(modules)
    )
    _write(root / "Package.swift", f'// swift-tools-version:5.5\nimport PackageDescription\nlet package = Package(name: "Demo", targets: [\n{targets}\n])\n')
    for i in range(modules):
        for j in range(FILES):
            imports = "".join(f"import M{k}\n" for k in deps[i])
            fields = "".join(f"    var dep{k}: C{k}_0? = nil\n" for k in deps[i])
            _write(root / "Sources" / f"M{i}" / f"C{i}_{j}.swift", f"{imports}\npublic class C{i}_{j} {{\n{fields}}}\n")


def c(root: Path, modules: int, rng: random.Random) -> None:
    for i in range(modules):
        for j in range(FILES):
            inc = "".join(f'#include "../m{k}/f{l}.h"\n' for k, l in _targets(rng, modules, i))
            _write(root / "src" / f"m{i}" / f"f{j}.c", inc + f"int f{i}_{j}(void) {{ return {j}; }}\n")
            _write(root / "src" / f"m{i}" / f"f{j}.h", f"int f{i}_{j}(void);\n")


LANGUAGES = {
    "python": python, "javascript": javascript, "typescript": typescript, "go": go, "rust": rust,
    "java": java, "kotlin": kotlin, "ruby": ruby, "php": php, "csharp": csharp, "swift": swift, "c": c,
}


def generate(language: str, root: Path, modules: int, seed: int = 7) -> None:
    root.mkdir(parents=True, exist_ok=True)
    LANGUAGES[language](root, modules, random.Random(seed))  # nosec B311 - fixed-seed synthetic fixture, not security
