#!/usr/bin/env python3
"""Build a labelled query set from a repository's own syntax.

The labels must not come from Aletheore's output: a set derived from the thing
it measures cannot catch that thing being wrong. This script reads the
repository with Python's `ast` module only — no Aletheore import, no scan
required — and writes the queries and their expected answers.

    python3 benchmarks/vscode-extension/labels/generate.py \
        --repo /path/to/itsdangerous --name itsdangerous --pin 2.2.0 \
        --out benchmarks/vscode-extension/labels/itsdangerous.json

What it produces:

- `dependents`: for every Python file, the files that import it directly.
  Relative imports are resolved against the importing module's own package, so
  `from .encoding import want_bytes` counts for `itsdangerous/encoding.py`.
- `calls`: the functions and methods each file defines, as `file:symbol`
  queries. No expected edge list: the benchmark compares those against the CLI,
  which is a second implementation, not a hand label.
- `secrets`: deliberately absent. A repository may contain test fixtures that
  look like secrets, and deciding by hand what the scanner should say would be
  a label written by looking at the answer.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="repository checkout")
    parser.add_argument("--name", required=True, help="label name, e.g. itsdangerous")
    parser.add_argument("--pin", default="", help="tag or commit the checkout is pinned to")
    parser.add_argument("--out", required=True, help="output JSON file")
    return parser.parse_args()


def python_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*.py")
        if ".aletheore" not in path.parts and ".venv" not in path.parts and not path.name.startswith(".")
    )


def relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def module_suffix(path: Path) -> str:
    """The import-shaped tail of a path: `src/itsdangerous/encoding.py` -> `itsdangerous/encoding`."""
    parts = list(path.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return "/".join(parts)


def resolve(module: str, by_suffix: dict[str, str]) -> str | None:
    """Find the file a dotted module name refers to, tolerating a `src/` prefix."""
    wanted = module.replace(".", "/")
    if wanted in by_suffix:
        return by_suffix[wanted]
    hits = [suffix for suffix in by_suffix if suffix.endswith(f"/{wanted}")]
    if not hits:
        return None
    # The shortest suffix is the least ambiguous (a top-level module over a nested one).
    return by_suffix[min(hits, key=len)]


def imported_module(node: ast.AST, package: str) -> str | None:
    """Absolute module name for an import statement, or None when it is not a module import."""
    if isinstance(node, ast.Import):
        return node.names[0].name if node.names else None
    if not isinstance(node, ast.ImportFrom):
        return None
    if node.level:
        # A relative import counts from the importing module's package; the
        # leading `src/` in a checkout is not part of the package name, so the
        # suffix match in `resolve` absorbs it.
        base = package.split("/") if package else []
        for _ in range(node.level - 1):
            base = base[:-1]
        prefix = "/".join(base)
        relative_part = node.module.replace(".", "/") if node.module else ""
        joined = f"{prefix}/{relative_part}".strip("/")
        return joined or None
    return node.module


def direct_dependents(root: Path, files: list[Path]) -> dict[str, set[str]]:
    by_suffix = {module_suffix(path.relative_to(root)): relative(root, path) for path in files}
    dependents: dict[str, set[str]] = {relative(root, path): set() for path in files}
    for path in files:
        rel = relative(root, path)
        package = rel.rsplit("/", 1)[0] if "/" in rel else ""
        try:
            tree = ast.parse(path.read_text(encoding="utf8"), filename=rel)
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            module = imported_module(node, package)
            if not module:
                continue
            target = resolve(module, by_suffix)
            # A file importing itself is not a dependent.
            if target and target != rel:
                dependents[target].add(rel)
    return dependents


def defined_symbols(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError):
        return []
    symbols: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append(node.name)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and not child.name.startswith("_"):
                    symbols.append(f"{node.name}.{child.name}")
    return symbols


def git_commit(root: Path) -> str:
    """Read HEAD without spawning git.

    This file is scanned by the project's own static analysis, and a
    `subprocess.run(["git", ...])` here reads as process execution with a
    partial path. Reading `.git` is both quieter and enough: HEAD names a ref,
    the ref file or `packed-refs` holds the commit.
    """
    dot = root / ".git"
    if dot.is_file():
        # A worktree or submodule keeps a `.git` file pointing at the real dir.
        marker = dot.read_text(encoding="utf8").strip()
        if marker.startswith("gitdir:"):
            target = Path(marker.split("gitdir:", 1)[1].strip())
            dot = target if target.is_absolute() else (root / target).resolve()
    try:
        head = (dot / "HEAD").read_text(encoding="utf8").strip()
    except OSError:
        return ""
    if not head.startswith("ref:"):
        return head
    ref = head.split("ref:", 1)[1].strip()
    ref_file = dot / ref
    if ref_file.is_file():
        return ref_file.read_text(encoding="utf8").strip()
    try:
        for line in (dot / "packed-refs").read_text(encoding="utf8").splitlines():
            if line and not line.startswith("#") and line.endswith(f" {ref}"):
                return line.split()[0]
    except OSError:
        pass
    return ""


def main() -> int:
    args = parse_args()
    root = Path(args.repo).resolve()
    files = python_files(root)
    if not files:
        print(f"no Python files under {root}", file=sys.stderr)
        return 1
    dependents = direct_dependents(root, files)
    calls = []
    for path in files:
        rel = relative(root, path)
        for symbol in defined_symbols(path):
            calls.append({"file": rel, "symbol": symbol})
    label = {
        "name": args.name,
        "pin": args.pin,
        "commit": git_commit(root),
        "generatedBy": "benchmarks/vscode-extension/labels/generate.py (python ast; not Aletheore output)",
        "files": len(files),
        "dependents": [
            {"path": path, "expect": sorted(importers)} for path, importers in sorted(dependents.items())
        ],
        "calls": calls,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(label, indent=2) + "\n", encoding="utf8")
    print(f"{out}: {len(label['dependents'])} dependents queries, {len(calls)} call queries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
