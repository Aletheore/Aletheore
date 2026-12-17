#!/usr/bin/env python3
"""Reproduce synthetic parser/path benchmarks and score pinned local reports."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess  # nosec B404 - benchmark subprocesses use fixed argv and never invoke a shell
import sys
import tempfile
import time
from pathlib import Path

try:
    import resource
except ImportError:
    resource = None

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from aletheore.coverage_reports import (  # noqa: E402
    CoverageReportError,
    normalize_source_path,
    parse_coverage_report,
    parse_lcov,
)

MIB = 1024 * 1024


def _rss_mib() -> float | None:
    if resource is None:
        return None
    try:
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (AttributeError, OSError):
        return None
    if platform.system() == "Darwin":
        value /= MIB
    else:
        value /= 1024
    return round(value, 1)


def _mapping_cases(root: Path) -> list[tuple[str, str | None, str]]:
    entries = [
        "src/a.py",
        "src/pkg/mod.py",
        "tests/test_a.py",
        "pkg/lib.rs",
        "generated/missing.py",
        "deep/nested/file.ts",
        "README.md",
        "scripts/check.sh",
        "src/file with spaces.py",
        "gone/never-created.py",
    ]
    name = root.name
    cases = []
    for relative in entries:
        cases.extend(
            [
                (relative, None, relative),
                (f"/agent/work/{name}/{relative}", None, relative),
                (f"C:\\agent\\work\\{name}\\{relative.replace('/', chr(92))}", None, relative),
            ]
        )
    cases.extend(
        [
            ("file.py", f"/agent/work/{name}/src", "src/file.py"),
            ("file.py", f"C:\\agent\\work\\{name}\\src", "src/file.py"),
            ("../tests/test.py", f"C:\\agent\\work\\{name}\\pkg", "tests/test.py"),
        ]
    )
    return cases


def run_path_benchmark(root: Path) -> None:
    cases = _mapping_cases(root)
    failures = []
    started = time.perf_counter()
    for source, cwd, expected in cases:
        actual = normalize_source_path(source, root, report_cwd=cwd)
        if actual != expected:
            failures.append({"source": source, "cwd": cwd, "expected": expected, "actual": actual})
    elapsed = time.perf_counter() - started
    print(
        json.dumps(
            {
                "benchmark": "path-normalization",
                "cases": len(cases),
                "passed": len(cases) - len(failures),
                "elapsed_ms": round(elapsed * 1000, 3),
                "failures": failures,
            },
            sort_keys=True,
        )
    )
    if failures:
        raise SystemExit(1)


def run_synthetic_lcov_benchmark(root: Path, locations: int = 100_000) -> None:
    with tempfile.TemporaryDirectory(prefix="coverage-ingest-") as directory:
        report_path = Path(directory) / "synthetic.info"
        per_file = locations // 10
        remainder = locations % 10
        with report_path.open("w", encoding="utf-8", newline="\n") as report:
            for index in range(10):
                count = per_file + (1 if index < remainder else 0)
                report.write(f"TN:synthetic-{index}\nSF:src/module-{index}.py\n")
                for line in range(1, count + 1):
                    report.write(f"DA:{line},{int(line % 2 == 0)}\n")
                covered = count // 2
                report.write(f"LF:{count}\nLH:{covered}\nend_of_record\n")
        started = time.perf_counter()
        parsed = parse_lcov(report_path, root)
        elapsed = time.perf_counter() - started
        actual = parsed.covered_lines + parsed.missed_lines
        if actual != locations:
            raise SystemExit(f"synthetic report yielded {actual} lines; expected {locations}")
        print(
            json.dumps(
                {
                    "benchmark": "synthetic-lcov",
                    "files": len(parsed.files),
                    "lines": actual,
                    "elapsed_ms": round(elapsed * 1000, 3),
                    "lines_per_second": round(actual / elapsed) if elapsed else None,
                    "peak_rss_mib_process": _rss_mib(),
                },
                sort_keys=True,
            )
        )


def _repo_commit(repo: Path) -> str:
    git = shutil.which("git")
    if git is None:
        raise ValueError("git executable was not found on PATH")
    result = subprocess.run(
        [str(Path(git).resolve()), "rev-parse", "HEAD"],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )  # nosec B603 - absolute Git executable with fixed argv; reads HEAD and never invokes a shell
    if result.returncode:
        raise ValueError(f"{repo} is not a readable Git checkout: {result.stderr.strip()}")
    return result.stdout.strip()


def _check_manifest(path: Path) -> None:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    repositories = manifest.get("repositories")
    if not isinstance(repositories, list) or len(repositories) < 5:
        raise ValueError(f"{path}: the accuracy gate requires at least five pinned repositories")
    if not any(item.get("role") == "held-out" for item in repositories if isinstance(item, dict)):
        raise ValueError(f"{path}: at least one repository must have role 'held-out'")
    if any(
        not isinstance(item, dict) or item.get("role") not in ("development", "held-out")
        for item in repositories
    ):
        raise ValueError(f"{path}: each repository role must be 'development' or 'held-out'")
    seen = set()
    seen_paths = set()
    ordered_repositories = sorted(repositories, key=lambda item: item["role"] != "held-out")
    for repository in ordered_repositories:
        name = repository["name"]
        if name in seen:
            raise ValueError(f"{path}: duplicate repository {name!r}")
        seen.add(name)
        repo = Path(repository["path"]).expanduser().resolve()
        if repo in seen_paths:
            raise ValueError(f"{path}: multiple entries refer to the same checkout {repo}")
        seen_paths.add(repo)
        expected_commit = repository["commit"].lower()
        if len(expected_commit) not in (40, 64) or any(
            character not in "0123456789abcdef" for character in expected_commit
        ):
            raise ValueError(f"{path}: {name} must pin a full 40- or 64-character commit SHA")
        actual_commit = _repo_commit(repo)
        if actual_commit != expected_commit:
            raise ValueError(f"{name}: HEAD is {actual_commit}, manifest pins {expected_commit}")
        reports = repository.get("reports")
        if not isinstance(reports, list) or not reports:
            raise ValueError(f"{path}: {name} must define at least one report")
        for item in reports:
            report_path = Path(item["path"])
            if not report_path.is_absolute():
                report_path = repo / report_path
            expected = item.get("producer_totals")
            if not isinstance(expected, dict) or not {
                "covered_lines",
                "total_lines",
            }.issubset(expected):
                raise ValueError(f"{name}: every report needs independent producer line totals")
            tolerance = item.get("branch_tolerance", 0)
            if isinstance(tolerance, bool) or not isinstance(tolerance, int) or tolerance < 0:
                raise ValueError(f"{name}/{item['format']}: branch_tolerance must be a non-negative integer")
            started = time.perf_counter()
            report = parse_coverage_report(
                report_path,
                item["format"],
                repo,
                report_cwd=item.get("report_cwd"),
                branch_tolerance=tolerance,
            )
            elapsed = time.perf_counter() - started
            observed = {
                "covered_lines": report.covered_lines,
                "total_lines": report.covered_lines + report.missed_lines,
                "covered_branches": report.covered_branches,
                "total_branches": (
                    report.covered_branches + report.missed_branches
                    if report.covered_branches is not None and report.missed_branches is not None
                    else None
                ),
            }
            for field in ("covered_lines", "total_lines"):
                if observed[field] != expected[field]:
                    raise ValueError(
                        f"{name}/{item['format']}: {field} {observed[field]} != "
                        f"producer total {expected[field]}"
                    )
            for field in ("covered_branches", "total_branches"):
                producer_value = expected.get(field)
                observed_value = observed[field]
                if producer_value is not None:
                    if observed_value is None or abs(observed_value - producer_value) > tolerance:
                        raise ValueError(
                            f"{name}/{item['format']}: {field} {observed_value} differs from "
                            f"producer total {producer_value} by more than {tolerance}"
                        )
            print(
                json.dumps(
                    {
                        "benchmark": "pinned-report",
                        "repository": name,
                        "role": repository["role"],
                        "commit": actual_commit,
                        "format": report.format,
                        "producer": item.get("producer_command"),
                        "producer_totals": expected,
                        "parsed_totals": observed,
                        "branch_tolerance": tolerance,
                        "files": len(report.files),
                        "elapsed_ms": round(elapsed * 1000, 3),
                    },
                    sort_keys=True,
                )
            )
    print(json.dumps({"benchmark": "pinned-corpus", "repositories": len(seen)}, sort_keys=True))


def _large_probe(path: Path) -> int:
    started = time.perf_counter()
    try:
        parse_lcov(path, ROOT)
    except CoverageReportError as exc:
        result = {
            "benchmark": "oversized-input",
            "input_bytes": path.stat().st_size,
            "rejected_as_expected": "limit is" in str(exc),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
            "peak_rss_mib": _rss_mib(),
            "message": str(exc),
        }
        print(json.dumps(result, sort_keys=True))
        return 0 if result["rejected_as_expected"] else 1
    print(json.dumps({"benchmark": "oversized-input", "rejected_as_expected": False}))
    return 1


def run_large_input_benchmark(size_mib: int) -> None:
    with tempfile.TemporaryDirectory(prefix="coverage-ingest-large-") as directory:
        path = Path(directory) / "oversized.info"
        target_bytes = size_mib * MIB
        chunk = b"x" * MIB
        with path.open("wb") as stream:
            remaining = target_bytes
            while remaining:
                block = chunk[: min(remaining, len(chunk))]
                stream.write(block)
                remaining -= len(block)
        result = subprocess.run(  # nosec B603 - this absolute Python interpreter runs this script with a temp input; no shell
            [str(Path(sys.executable).resolve()), str(Path(__file__).resolve()), "--large-probe", str(path)],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.stdout:
            print(result.stdout.strip())
        if result.returncode:
            raise SystemExit(result.stderr.strip() or "large-input probe failed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, help="JSON manifest for pinned local repositories and reports")
    parser.add_argument(
        "--large-input",
        action="store_true",
        help="generate and measure a 101 MiB report rejected by the default 64 MiB limit",
    )
    parser.add_argument("--large-input-mib", type=int, default=101)
    parser.add_argument("--large-probe", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.large_probe:
        raise SystemExit(_large_probe(args.large_probe))
    if args.large_input_mib <= 100:
        parser.error("--large-input-mib must exceed 100")
    with tempfile.TemporaryDirectory(prefix="coverage-ingest-map-") as directory:
        mapping_root = Path(directory) / "coverage-fixture"
        mapping_root.mkdir()
        run_path_benchmark(mapping_root)
    run_synthetic_lcov_benchmark(ROOT)
    if args.manifest:
        _check_manifest(args.manifest.resolve())
    if args.large_input:
        run_large_input_benchmark(args.large_input_mib)


if __name__ == "__main__":
    main()
