"""Bounded parsers for common coverage report formats.

The parsers deliberately stop at a normalized per-file representation. They
do not read repository files or modify AIR, which lets report ingestion be
integrated independently from scan and index changes.
"""

from __future__ import annotations

import json
import posixpath
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

DEFAULT_MAX_REPORT_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_FILES = 100_000
DEFAULT_MAX_LOCATIONS = 1_000_000
_MAX_LCOV_LINE_BYTES = 1024 * 1024
_CONDITION_COUNTS = re.compile(r"\((\d+)\s*/\s*(\d+)\)")
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:/")
CONVENTIONAL_REPORT_PATHS = (
    "coverage/lcov.info",
    "lcov.info",
    "coverage.xml",
    "coverage/coverage.xml",
    "coverage.json",
    "coverage/coverage.json",
)


class CoverageReportError(ValueError):
    """A coverage report is malformed, unsupported, or exceeds configured limits."""


def infer_coverage_format(report_path: str | Path) -> str:
    """Infer a supported report format from its conventional filename suffix."""
    suffix = Path(report_path).suffix.lower()
    if suffix in (".info", ".lcov"):
        return "lcov"
    if suffix == ".xml":
        return "cobertura"
    if suffix == ".json":
        return "coverage.py-json"
    raise CoverageReportError(
        f"cannot infer coverage report format from {report_path}; use .info, .lcov, .xml, or .json"
    )


def discover_coverage_reports(repo_root: str | Path) -> list[tuple[Path, str]]:
    """Return conventional reports in deterministic preference order."""
    root = Path(repo_root)
    reports = []
    for relative_path in CONVENTIONAL_REPORT_PATHS:
        candidate = root / relative_path
        if candidate.is_file():
            reports.append((candidate, infer_coverage_format(candidate)))
    return reports


@dataclass(frozen=True)
class CoverageFile:
    """Coverage for one normalized repository-relative source path."""

    path: str
    covered_lines: tuple[int, ...]
    missed_lines: tuple[int, ...]
    covered_branches: int | None = None
    missed_branches: int | None = None


@dataclass(frozen=True)
class CoverageTotals:
    """Producer-reported totals, when the input format includes them."""

    covered_lines: int | None = None
    total_lines: int | None = None
    covered_branches: int | None = None
    total_branches: int | None = None


@dataclass(frozen=True)
class CoverageReport:
    """Parsed report with stable file paths and optional producer totals."""

    format: str
    files: tuple[CoverageFile, ...]
    reported_totals: CoverageTotals = CoverageTotals()

    @property
    def covered_lines(self) -> int:
        return sum(len(file.covered_lines) for file in self.files)

    @property
    def missed_lines(self) -> int:
        return sum(len(file.missed_lines) for file in self.files)

    @property
    def covered_branches(self) -> int | None:
        counts = [file.covered_branches for file in self.files]
        if not any(count is not None for count in counts):
            return None
        return sum(count for count in counts if count is not None)

    @property
    def missed_branches(self) -> int | None:
        counts = [file.missed_branches for file in self.files]
        if not any(count is not None for count in counts):
            return None
        return sum(count for count in counts if count is not None)


@dataclass
class _FileData:
    lines: dict[int, bool] = field(default_factory=dict)
    branches: dict[tuple[int, str, str], bool] = field(default_factory=dict)
    branch_counts: list[int] | None = None


class _ReportBuilder:
    def __init__(
        self,
        repo_root: str | Path,
        report_cwd: str | Path | None,
        max_files: int,
        max_locations: int,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.report_cwd = report_cwd
        self.max_files = max_files
        self.max_locations = max_locations
        self.files: dict[str, _FileData] = {}
        self.locations = 0

    def file(self, raw_path: str) -> tuple[str, _FileData]:
        path = normalize_source_path(raw_path, self.repo_root, report_cwd=self.report_cwd)
        return self.file_normalized(path)

    def file_normalized(self, path: str) -> tuple[str, _FileData]:
        if path not in self.files:
            if len(self.files) >= self.max_files:
                raise CoverageReportError(f"coverage report exceeds the {self.max_files} file limit")
            self.files[path] = _FileData()
        return path, self.files[path]

    def add_line(self, path: str, data: _FileData, line: int, covered: bool) -> None:
        if line <= 0:
            raise CoverageReportError(f"{path}: line numbers must be positive")
        if line not in data.lines:
            self._add_location()
            data.lines[line] = covered
        else:
            data.lines[line] = data.lines[line] or covered

    def add_branch(
        self, path: str, data: _FileData, key: tuple[int, str, str], covered: bool
    ) -> None:
        if key[0] <= 0:
            raise CoverageReportError(f"{path}: branch line numbers must be positive")
        if key not in data.branches:
            self._add_location()
            data.branches[key] = covered
        else:
            data.branches[key] = data.branches[key] or covered

    def add_branch_counts(
        self, path: str, data: _FileData, covered: int, total: int
    ) -> None:
        if covered < 0 or total < 0 or covered > total:
            raise CoverageReportError(f"{path}: invalid branch coverage counts {covered}/{total}")
        if data.branch_counts is None:
            data.branch_counts = [0, 0]
        data.branch_counts[0] += covered
        data.branch_counts[1] += total - covered
        self._add_location(total)

    def _add_location(self, count: int = 1) -> None:
        self.locations += count
        if self.locations > self.max_locations:
            raise CoverageReportError(
                f"coverage report exceeds the {self.max_locations} line/branch location limit"
            )

    def build(
        self,
        report_format: str,
        totals: CoverageTotals = CoverageTotals(),
        *,
        branch_tolerance: int = 0,
    ) -> CoverageReport:
        if not self.files:
            raise CoverageReportError(f"{report_format} report contains no source files")
        files = []
        for path, data in sorted(self.files.items()):
            if data.branch_counts is not None:
                covered_branches, missed_branches = data.branch_counts
            elif data.branches:
                covered_branches = sum(data.branches.values())
                missed_branches = len(data.branches) - covered_branches
            else:
                covered_branches = missed_branches = None
            files.append(
                CoverageFile(
                    path=path,
                    covered_lines=tuple(sorted(line for line, covered in data.lines.items() if covered)),
                    missed_lines=tuple(sorted(line for line, covered in data.lines.items() if not covered)),
                    covered_branches=covered_branches,
                    missed_branches=missed_branches,
                )
            )
        observed_covered = sum(len(file.covered_lines) for file in files)
        observed_total = observed_covered + sum(len(file.missed_lines) for file in files)
        if totals.covered_lines is not None and totals.covered_lines != observed_covered:
            raise CoverageReportError(
                f"{report_format} covered-line total is {totals.covered_lines}, "
                f"normalized file entries yield {observed_covered}"
            )
        if totals.total_lines is not None and totals.total_lines != observed_total:
            raise CoverageReportError(
                f"{report_format} line total is {totals.total_lines}, "
                f"normalized file entries yield {observed_total}"
            )
        has_branch_data = any(
            file.covered_branches is not None or file.missed_branches is not None
            for file in files
        )
        observed_branches = sum(
            file.covered_branches or 0 for file in files
        ) + sum(file.missed_branches or 0 for file in files)
        if (
            totals.total_branches is not None
            and (has_branch_data or totals.total_branches == 0)
            and abs(totals.total_branches - observed_branches) > branch_tolerance
        ):
            raise CoverageReportError(
                f"{report_format} branch total {totals.total_branches} differs from "
                f"normalized file entries {observed_branches} by more than {branch_tolerance}"
            )
        observed_covered_branches = sum(file.covered_branches or 0 for file in files)
        if (
            totals.covered_branches is not None
            and (has_branch_data or totals.total_branches == 0)
            and abs(totals.covered_branches - observed_covered_branches) > branch_tolerance
        ):
            raise CoverageReportError(
                f"{report_format} covered-branch total {totals.covered_branches} differs from "
                f"normalized file entries {observed_covered_branches} by more than {branch_tolerance}"
            )
        return CoverageReport(report_format, tuple(files), totals)


def _validate_limits(max_report_bytes: int, max_files: int, max_locations: int) -> None:
    for name, value in (
        ("max_report_bytes", max_report_bytes),
        ("max_files", max_files),
        ("max_locations", max_locations),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")


def _validate_branch_tolerance(branch_tolerance: int) -> None:
    if isinstance(branch_tolerance, bool) or not isinstance(branch_tolerance, int) or branch_tolerance < 0:
        raise ValueError("branch_tolerance must be a non-negative integer")


def _check_file_size(path: Path, max_report_bytes: int) -> None:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise CoverageReportError(f"cannot access coverage report {path}: {exc}") from exc
    if size > max_report_bytes:
        raise CoverageReportError(
            f"coverage report {path} is {size} bytes; limit is {max_report_bytes} bytes"
        )


class _BoundedReader:
    def __init__(self, stream: BinaryIO, path: Path, limit: int) -> None:
        self.stream = stream
        self.path = path
        self.limit = limit
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        remaining = self.limit - self.bytes_read
        data = self.stream.read(remaining + 1 if size < 0 else min(size, remaining + 1))
        self.bytes_read += len(data)
        if self.bytes_read > self.limit:
            raise CoverageReportError(
                f"coverage report {self.path} exceeds the {self.limit} byte limit"
            )
        return data

    def readline(self, size: int = -1) -> bytes:
        remaining = self.limit - self.bytes_read
        data = self.stream.readline(remaining + 1 if size < 0 else min(size, remaining + 1))
        self.bytes_read += len(data)
        if self.bytes_read > self.limit:
            raise CoverageReportError(
                f"coverage report {self.path} exceeds the {self.limit} byte limit"
            )
        return data


def _absolute_parts(path: str) -> tuple[bool, tuple[str, ...]]:
    value = path.replace("\\", "/")
    is_absolute = value.startswith("/") or bool(_WINDOWS_DRIVE.match(value))
    if _WINDOWS_DRIVE.match(value):
        value = value[2:]
    normalized = posixpath.normpath(value)
    return is_absolute, tuple(part for part in normalized.split("/") if part not in ("", "."))


def _root_relative(parts: tuple[str, ...], root_parts: tuple[str, ...]) -> str | None:
    if len(parts) < len(root_parts):
        return None
    lowered_parts = tuple(part.casefold() for part in parts)
    lowered_root = tuple(part.casefold() for part in root_parts)
    for start in range(len(parts) - len(root_parts), -1, -1):
        if lowered_parts[start : start + len(root_parts)] == lowered_root:
            suffix = parts[start + len(root_parts) :]
            return posixpath.normpath("/".join(suffix) or ".")
    return None


def _external_path(parts: tuple[str, ...], drive: str = "") -> str:
    safe_parts = [part for part in parts if part not in ("", ".", "..")]
    prefix = f"external/{drive}/" if drive else "external/"
    return posixpath.normpath(prefix + "/".join(safe_parts))


def normalize_source_path(
    source_path: str,
    repo_root: str | Path,
    *,
    report_cwd: str | Path | None = None,
) -> str:
    """Return a stable repo-relative path without requiring the file to exist.

    Absolute paths from another machine are mapped by the repository-root
    suffix; paths that cannot be associated with the checkout are retained
    below ``external/`` rather than discarded or allowed to escape the root.
    """
    if not isinstance(source_path, str) or not source_path.strip():
        raise CoverageReportError("coverage source path must be a non-empty string")

    root = Path(repo_root).resolve()
    root_posix = root.as_posix().rstrip("/") or "/"
    root_parts = tuple(part for part in root_posix.split("/") if part)
    raw = source_path.strip().replace("\\", "/")
    raw_absolute, raw_parts = _absolute_parts(raw)

    if raw_absolute:
        if not _WINDOWS_DRIVE.match(raw):
            try:
                relative = Path(raw).resolve(strict=False).relative_to(root).as_posix()
                return relative or "."
            except (OSError, ValueError):
                pass
        relative = _root_relative(raw_parts, root_parts[-1:])
        if relative is not None:
            return relative

    else:
        cwd_text = str(report_cwd).replace("\\", "/") if report_cwd is not None else root_posix
        cwd_absolute, cwd_parts = _absolute_parts(cwd_text)
        cwd_relative: str | None = None
        if cwd_absolute:
            try:
                cwd_relative = Path(cwd_text).resolve(strict=False).relative_to(root).as_posix()
            except (OSError, ValueError):
                cwd_relative = _root_relative(cwd_parts, root_parts[-1:])
                if cwd_relative is None and cwd_parts and root_parts and cwd_parts[-1].casefold() == root_parts[-1].casefold():
                    cwd_relative = "."
        else:
            cwd_relative = posixpath.normpath(cwd_text)
        combined = posixpath.normpath(posixpath.join(cwd_relative or ".", raw))
        if combined == ".":
            return combined
        if combined != ".." and not combined.startswith("../") and not combined.startswith("/"):
            return combined
        return _external_path(tuple(part for part in raw.split("/") if part))

    drive = raw[0].upper() if _WINDOWS_DRIVE.match(raw) else ""
    return _external_path(raw_parts, drive)


def _builder(
    repo_root: str | Path,
    report_cwd: str | Path | None,
    max_files: int,
    max_locations: int,
) -> _ReportBuilder:
    return _ReportBuilder(repo_root, report_cwd, max_files, max_locations)


def parse_lcov(
    report_path: str | Path,
    repo_root: str | Path,
    *,
    report_cwd: str | Path | None = None,
    max_report_bytes: int = DEFAULT_MAX_REPORT_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
    max_locations: int = DEFAULT_MAX_LOCATIONS,
    branch_tolerance: int = 0,
) -> CoverageReport:
    """Parse LCOV ``.info`` records without loading the report into memory."""
    _validate_limits(max_report_bytes, max_files, max_locations)
    _validate_branch_tolerance(branch_tolerance)
    path = Path(report_path)
    _check_file_size(path, max_report_bytes)
    builder = _builder(repo_root, report_cwd, max_files, max_locations)
    record_path: str | None = None
    record_lines: dict[int, bool] = {}
    record_branches: dict[tuple[int, str, str], bool] = {}
    declared_lines: dict[str, int] = {}
    declared_branches: dict[str, int] = {}
    reported_lines = covered_lines = reported_branches = covered_branches = 0
    has_all_lf = has_all_lh = has_all_brf = has_all_brh = True
    saw_record = False

    def finish_record(line_number: int) -> None:
        nonlocal record_path, record_lines, record_branches, saw_record
        nonlocal reported_lines, covered_lines, reported_branches, covered_branches
        nonlocal has_all_lf, has_all_lh, has_all_brf, has_all_brh
        if record_path is None:
            raise CoverageReportError(f"{path}:{line_number}: end_of_record without an SF source")
        normalized, data = builder.file(record_path)
        for line, covered in record_lines.items():
            builder.add_line(normalized, data, line, covered)
        for branch, covered in record_branches.items():
            builder.add_branch(normalized, data, branch, covered)
        if "LF" in declared_lines and declared_lines["LF"] != len(record_lines):
            raise CoverageReportError(
                f"{path}:{line_number}: LF says {declared_lines['LF']} lines, "
                f"but record has {len(record_lines)} DA entries"
            )
        actual_covered = sum(record_lines.values())
        if "LH" in declared_lines and declared_lines["LH"] != actual_covered:
            raise CoverageReportError(
                f"{path}:{line_number}: LH says {declared_lines['LH']} covered lines, "
                f"but record has {actual_covered}"
            )
        if "BRF" in declared_branches and record_branches and declared_branches["BRF"] != len(record_branches):
            raise CoverageReportError(
                f"{path}:{line_number}: BRF says {declared_branches['BRF']} branches, "
                f"but record has {len(record_branches)} BRDA entries"
            )
        if declared_branches.get("BRF", 0) > 0 and not record_branches:
            raise CoverageReportError(
                f"{path}:{line_number}: BRF reports branches but the record has no BRDA entries"
            )
        actual_covered_branches = sum(record_branches.values())
        if "BRH" in declared_branches and record_branches and declared_branches["BRH"] != actual_covered_branches:
            raise CoverageReportError(
                f"{path}:{line_number}: BRH says {declared_branches['BRH']} covered branches, "
                f"but record has {actual_covered_branches}"
            )
        reported_lines += declared_lines.get("LF", len(record_lines))
        covered_lines += declared_lines.get("LH", actual_covered)
        reported_branches += declared_branches.get("BRF", len(record_branches))
        covered_branches += declared_branches.get("BRH", actual_covered_branches)
        has_all_lf = has_all_lf and "LF" in declared_lines
        has_all_lh = has_all_lh and "LH" in declared_lines
        has_all_brf = has_all_brf and "BRF" in declared_branches
        has_all_brh = has_all_brh and "BRH" in declared_branches
        saw_record = True
        record_path = None
        record_lines = {}
        record_branches = {}
        declared_lines.clear()
        declared_branches.clear()

    try:
        with path.open("rb") as stream:
            reader = _BoundedReader(stream, path, max_report_bytes)
            line_number = 0
            while True:
                raw_line = reader.readline(_MAX_LCOV_LINE_BYTES + 1)
                if not raw_line:
                    break
                line_number += 1
                if line_number == 1 and raw_line.startswith(b"\xef\xbb\xbf"):
                    raw_line = raw_line[3:]
                if len(raw_line) > _MAX_LCOV_LINE_BYTES:
                    raise CoverageReportError(
                        f"{path}:{line_number}: LCOV line exceeds {_MAX_LCOV_LINE_BYTES} bytes"
                    )
                try:
                    line = raw_line.decode("utf-8").rstrip("\r\n")
                except UnicodeDecodeError as exc:
                    raise CoverageReportError(f"{path}:{line_number}: LCOV is not valid UTF-8") from exc
                if not line:
                    continue
                if line.startswith("SF:"):
                    if record_path is not None:
                        raise CoverageReportError(f"{path}:{line_number}: new SF before end_of_record")
                    record_path = line[3:]
                    if not record_path:
                        raise CoverageReportError(f"{path}:{line_number}: empty SF source path")
                elif line == "end_of_record":
                    finish_record(line_number)
                elif record_path is None:
                    if line.startswith("TN:") or line.startswith("VER:"):
                        continue
                    raise CoverageReportError(f"{path}:{line_number}: expected TN, VER, or SF record")
                elif line.startswith("DA:"):
                    fields = line[3:].split(",")
                    if len(fields) not in (2, 3):
                        raise CoverageReportError(f"{path}:{line_number}: malformed DA record")
                    try:
                        source_line, hits = int(fields[0]), int(fields[1])
                    except ValueError as exc:
                        raise CoverageReportError(f"{path}:{line_number}: DA values must be integers") from exc
                    if source_line <= 0 or hits < 0 or source_line in record_lines:
                        raise CoverageReportError(f"{path}:{line_number}: invalid or duplicate DA line")
                    record_lines[source_line] = hits > 0
                elif line.startswith("BRDA:"):
                    fields = line[5:].split(",")
                    if len(fields) != 4:
                        raise CoverageReportError(f"{path}:{line_number}: malformed BRDA record")
                    try:
                        source_line = int(fields[0])
                        taken = 0 if fields[3] == "-" else int(fields[3])
                    except ValueError as exc:
                        raise CoverageReportError(f"{path}:{line_number}: BRDA values must be valid integers") from exc
                    branch = (source_line, fields[1], fields[2])
                    if source_line <= 0 or taken < 0 or branch in record_branches:
                        raise CoverageReportError(f"{path}:{line_number}: invalid or duplicate BRDA branch")
                    record_branches[branch] = taken > 0
                elif line.startswith(("LF:", "LH:", "BRF:", "BRH:")):
                    key, value = line.split(":", 1)
                    try:
                        number = int(value)
                    except ValueError as exc:
                        raise CoverageReportError(f"{path}:{line_number}: {key} must be an integer") from exc
                    if number < 0:
                        raise CoverageReportError(f"{path}:{line_number}: {key} cannot be negative")
                    target = declared_lines if key in ("LF", "LH") else declared_branches
                    if key in target:
                        raise CoverageReportError(f"{path}:{line_number}: duplicate {key} summary")
                    target[key] = number
                elif line.startswith(("FN:", "FNDA:", "FNF:", "FNH:")):
                    continue
                else:
                    raise CoverageReportError(f"{path}:{line_number}: unsupported LCOV record {line.split(':', 1)[0]}")
        if record_path is not None:
            raise CoverageReportError(f"{path}: truncated LCOV record for {record_path!r} (missing end_of_record)")
    except OSError as exc:
        raise CoverageReportError(f"cannot read LCOV report {path}: {exc}") from exc

    if not saw_record:
        raise CoverageReportError(f"{path} is not an LCOV report or contains no source records")
    return builder.build(
        "lcov",
        CoverageTotals(
            covered_lines=covered_lines if has_all_lh else None,
            total_lines=reported_lines if has_all_lf else None,
            covered_branches=covered_branches if has_all_brh else None,
            total_branches=reported_branches if has_all_brf else None,
        ),
        branch_tolerance=branch_tolerance,
    )


def _read_json(path: Path, max_report_bytes: int) -> object:
    _check_file_size(path, max_report_bytes)
    try:
        with path.open("rb") as stream:
            raw = _BoundedReader(stream, path, max_report_bytes).read()
    except OSError as exc:
        raise CoverageReportError(f"cannot read coverage JSON {path}: {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise CoverageReportError(f"{path} is not UTF-8 JSON") from exc
    except json.JSONDecodeError as exc:
        raise CoverageReportError(
            f"{path} is malformed or truncated JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    except RecursionError as exc:
        raise CoverageReportError(f"{path} JSON nesting exceeds the parser limit") from exc
    except ValueError as exc:
        raise CoverageReportError(f"{path} contains an invalid JSON value: {exc}") from exc


def _integer_array(value: object, label: str, path: Path, limit: int) -> list[int]:
    if not isinstance(value, list):
        raise CoverageReportError(f"{path}: {label} must be an array")
    if len(value) > limit:
        raise CoverageReportError(f"{path}: {label} exceeds the {limit} location limit")
    if any(isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in value):
        raise CoverageReportError(f"{path}: {label} must contain positive integer line numbers")
    if len(set(value)) != len(value):
        raise CoverageReportError(f"{path}: {label} contains duplicate line numbers")
    return value


def _branch_array(
    value: object, label: str, path: Path, limit: int
) -> list[tuple[int, str, str]]:
    if not isinstance(value, list):
        raise CoverageReportError(f"{path}: {label} must be an array")
    if len(value) > limit:
        raise CoverageReportError(f"{path}: {label} exceeds the {limit} location limit")
    result = []
    for index, item in enumerate(value):
        if (
            not isinstance(item, list)
            or len(item) != 2
            or isinstance(item[0], bool)
            or not isinstance(item[0], int)
            or item[0] <= 0
            or isinstance(item[1], bool)
            or not isinstance(item[1], int)
        ):
            raise CoverageReportError(f"{path}: {label}[{index}] must be a [positive line, integer arc] pair")
        result.append((item[0], str(item[1]), ""))
    if len(set(result)) != len(result):
        raise CoverageReportError(f"{path}: {label} contains duplicate branches")
    return result


def parse_coveragepy_json(
    report_path: str | Path,
    repo_root: str | Path,
    *,
    report_cwd: str | Path | None = None,
    max_report_bytes: int = DEFAULT_MAX_REPORT_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
    max_locations: int = DEFAULT_MAX_LOCATIONS,
    branch_tolerance: int = 0,
) -> CoverageReport:
    """Parse the JSON report emitted by coverage.py with input-size limits."""
    _validate_limits(max_report_bytes, max_files, max_locations)
    _validate_branch_tolerance(branch_tolerance)
    path = Path(report_path)
    document = _read_json(path, max_report_bytes)
    if not isinstance(document, dict) or not isinstance(document.get("files"), dict):
        raise CoverageReportError(f"{path} is not a coverage.py JSON report (expected a top-level files object)")
    if not document["files"]:
        raise CoverageReportError(f"{path} coverage.py report contains no source files")

    builder = _builder(repo_root, report_cwd, max_files, max_locations)
    raw_covered = raw_total = raw_branches_covered = raw_branches_total = 0
    branches_available = False
    for raw_path, metrics in document["files"].items():
        if not isinstance(raw_path, str) or not isinstance(metrics, dict):
            raise CoverageReportError(f"{path}: each files entry must map a path to an object")
        if "executed_lines" not in metrics or "missing_lines" not in metrics:
            raise CoverageReportError(f"{path}: {raw_path!r} is missing executed_lines or missing_lines")
        executed = _integer_array(
            metrics["executed_lines"], f"{raw_path}.executed_lines", path, max_locations
        )
        missing = _integer_array(
            metrics["missing_lines"], f"{raw_path}.missing_lines", path, max_locations
        )
        if set(executed).intersection(missing):
            raise CoverageReportError(f"{path}: {raw_path!r} has lines both executed and missing")
        normalized, data = builder.file(raw_path)
        for line in executed:
            builder.add_line(normalized, data, line, True)
        for line in missing:
            builder.add_line(normalized, data, line, False)
        raw_covered += len(executed)
        raw_total += len(executed) + len(missing)

        has_branches = "executed_branches" in metrics or "missing_branches" in metrics
        if has_branches:
            if "executed_branches" not in metrics or "missing_branches" not in metrics:
                raise CoverageReportError(f"{path}: {raw_path!r} must include both branch arrays")
            executed_branches = _branch_array(
                metrics["executed_branches"],
                f"{raw_path}.executed_branches",
                path,
                max_locations,
            )
            missing_branches = _branch_array(
                metrics["missing_branches"],
                f"{raw_path}.missing_branches",
                path,
                max_locations,
            )
            if set(executed_branches).intersection(missing_branches):
                raise CoverageReportError(f"{path}: {raw_path!r} has branches both executed and missing")
            branches_available = True
            for branch in executed_branches:
                builder.add_branch(normalized, data, branch, True)
            for branch in missing_branches:
                builder.add_branch(normalized, data, branch, False)
            raw_branches_covered += len(executed_branches)
            raw_branches_total += len(executed_branches) + len(missing_branches)

    totals = document.get("totals")
    if totals is not None:
        if not isinstance(totals, dict):
            raise CoverageReportError(f"{path}: totals must be an object")
        for field_name, expected in (("covered_lines", raw_covered), ("num_statements", raw_total)):
            if field_name in totals:
                actual = totals[field_name]
                if isinstance(actual, bool) or not isinstance(actual, int) or actual < 0:
                    raise CoverageReportError(f"{path}: totals.{field_name} must be a non-negative integer")
                if abs(actual - expected) > branch_tolerance:
                    raise CoverageReportError(
                        f"{path}: totals.{field_name} is {actual!r}, parsed file entries yield {expected}"
                    )
        for field_name, expected in (
            ("covered_branches", raw_branches_covered),
            ("num_branches", raw_branches_total),
        ):
            if field_name in totals:
                actual = totals[field_name]
                if isinstance(actual, bool) or not isinstance(actual, int) or actual < 0:
                    raise CoverageReportError(f"{path}: totals.{field_name} must be a non-negative integer")
                if abs(actual - expected) > branch_tolerance:
                    raise CoverageReportError(
                        f"{path}: totals.{field_name} is {actual!r}, parsed branch entries yield "
                        f"{expected} by more than {branch_tolerance}"
                    )
    return builder.build(
        "coverage.py-json",
        CoverageTotals(
            covered_lines=totals.get("covered_lines") if isinstance(totals, dict) else None,
            total_lines=totals.get("num_statements") if isinstance(totals, dict) else None,
            covered_branches=(
                totals.get("covered_branches")
                if isinstance(totals, dict) and branches_available
                else None
            ),
            total_branches=(
                totals.get("num_branches")
                if isinstance(totals, dict) and branches_available
                else None
            ),
        ),
        branch_tolerance=branch_tolerance,
    )


def _summary_integer(root: ET.Element, name: str, path: Path) -> int | None:
    value = root.get(name)
    if value is None:
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise CoverageReportError(f"{path}: Cobertura {name} must be an integer") from exc
    if parsed < 0:
        raise CoverageReportError(f"{path}: Cobertura {name} cannot be negative")
    return parsed


def _cobertura_branch_counts(line: ET.Element, path: Path, source_path: str) -> tuple[int, int] | None:
    coverage = line.get("condition-coverage")
    if coverage is not None:
        match = _CONDITION_COUNTS.search(coverage)
        if not match:
            raise CoverageReportError(
                f"{path}: {source_path}: malformed Cobertura condition-coverage {coverage!r}"
            )
        covered, total = int(match.group(1)), int(match.group(2))
        if covered > total:
            raise CoverageReportError(f"{path}: {source_path}: condition coverage exceeds branch total")
        return covered, total
    conditions = line.findall("conditions/condition")
    if not conditions:
        return None
    covered = 0
    for condition in conditions:
        value = condition.get("coverage")
        if value is None:
            raise CoverageReportError(f"{path}: {source_path}: Cobertura condition is missing coverage")
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)%\s*", value)
        if not match or float(match.group(1)) > 100:
            raise CoverageReportError(f"{path}: {source_path}: invalid Cobertura condition coverage {value!r}")
        covered += float(match.group(1)) > 0
    return covered, len(conditions)


def parse_cobertura(
    report_path: str | Path,
    repo_root: str | Path,
    *,
    report_cwd: str | Path | None = None,
    max_report_bytes: int = DEFAULT_MAX_REPORT_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
    max_locations: int = DEFAULT_MAX_LOCATIONS,
    branch_tolerance: int = 0,
) -> CoverageReport:
    """Parse Cobertura XML incrementally, releasing completed class elements."""
    _validate_limits(max_report_bytes, max_files, max_locations)
    _validate_branch_tolerance(branch_tolerance)
    path = Path(report_path)
    _check_file_size(path, max_report_bytes)
    builder = _builder(repo_root, report_cwd, max_files, max_locations)
    stack: list[ET.Element] = []
    root: ET.Element | None = None
    raw_covered = raw_total = raw_branches_covered = raw_branches_total = 0
    branches_available = False
    try:
        with path.open("rb") as stream:
            reader = _BoundedReader(stream, path, max_report_bytes)
            for event, element in ET.iterparse(reader, events=("start", "end")):
                tag = element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""
                if event == "start":
                    stack.append(element)
                    if root is None:
                        root = element
                        if tag != "coverage":
                            raise CoverageReportError(f"{path} is not Cobertura XML (root element must be coverage)")
                    continue

                if tag == "class":
                    source_path = element.get("filename")
                    if not source_path:
                        raise CoverageReportError(f"{path}: Cobertura class is missing filename")
                    normalized = normalize_source_path(
                        source_path, builder.repo_root, report_cwd=report_cwd
                    )
                    source_elements = root.findall("sources/source") if root is not None else []
                    source_roots = [
                        source.text.strip()
                        for source in source_elements
                        if source.text and source.text.strip()
                    ]
                    if report_cwd is None and source_roots and not _absolute_parts(
                        source_path.replace("\\", "/")
                    )[0]:
                        source_relative = normalize_source_path(
                            ".", builder.repo_root, report_cwd=source_roots[0]
                        )
                        if source_relative != "." and not (
                            normalized == source_relative
                            or normalized.startswith(source_relative.rstrip("/") + "/")
                        ):
                            normalized = normalize_source_path(
                                source_path, builder.repo_root, report_cwd=source_roots[0]
                            )
                    normalized, data = builder.file_normalized(normalized)
                    seen_lines: set[int] = set()
                    for line_element in element.findall("lines/line"):
                        number_text = line_element.get("number")
                        hits_text = line_element.get("hits")
                        try:
                            number = int(number_text) if number_text is not None else 0
                            hits = int(hits_text) if hits_text is not None else -1
                        except ValueError as exc:
                            raise CoverageReportError(
                                f"{path}: {source_path}: Cobertura line number and hits must be integers"
                            ) from exc
                        if number <= 0 or hits < 0 or number in seen_lines:
                            raise CoverageReportError(
                                f"{path}: {source_path}: invalid or duplicate Cobertura line entry"
                            )
                        seen_lines.add(number)
                        builder.add_line(normalized, data, number, hits > 0)
                        raw_total += 1
                        raw_covered += hits > 0
                        if line_element.get("branch", "").lower() == "true":
                            counts = _cobertura_branch_counts(line_element, path, source_path)
                            if counts is not None:
                                branches_available = True
                                covered, total = counts
                                builder.add_branch_counts(normalized, data, covered, total)
                                raw_branches_covered += covered
                                raw_branches_total += total
                    if len(stack) > 1:
                        stack[-2].remove(element)
                    element.clear()
                elif tag == "package":
                    if len(stack) > 1:
                        stack[-2].remove(element)
                    element.clear()
                stack.pop()
    except CoverageReportError:
        raise
    except ET.ParseError as exc:
        location = f" at line {exc.position[0]}, column {exc.position[1]}" if getattr(exc, "position", None) else ""
        raise CoverageReportError(f"{path} is malformed or truncated Cobertura XML{location}: {exc}") from exc
    except RecursionError as exc:
        raise CoverageReportError(f"{path} Cobertura XML nesting exceeds the parser limit") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise CoverageReportError(f"cannot read Cobertura report {path}: {exc}") from exc

    if root is None:
        raise CoverageReportError(f"{path} is empty, not Cobertura XML")
    lines_covered = _summary_integer(root, "lines-covered", path)
    lines_valid = _summary_integer(root, "lines-valid", path)
    branches_covered = _summary_integer(root, "branches-covered", path)
    branches_valid = _summary_integer(root, "branches-valid", path)
    if lines_covered is not None and lines_covered != raw_covered:
        raise CoverageReportError(
            f"{path}: lines-covered is {lines_covered}, parsed class lines yield {raw_covered}"
        )
    if lines_valid is not None and lines_valid != raw_total:
        raise CoverageReportError(f"{path}: lines-valid is {lines_valid}, parsed class lines yield {raw_total}")
    if branches_covered is not None and branches_valid is not None and branches_covered > branches_valid:
        raise CoverageReportError(f"{path}: branches-covered exceeds branches-valid")
    if (
        branches_valid is not None
        and branches_available
        and abs(branches_valid - raw_branches_total) > branch_tolerance
    ):
        raise CoverageReportError(
            f"{path}: branches-valid {branches_valid} differs from parsed line conditions "
            f"{raw_branches_total} by more than {branch_tolerance}"
        )
    if (
        branches_covered is not None
        and branches_available
        and abs(branches_covered - raw_branches_covered) > branch_tolerance
    ):
        raise CoverageReportError(
            f"{path}: branches-covered {branches_covered} differs from parsed line conditions "
            f"{raw_branches_covered} by more than {branch_tolerance}"
        )
    return builder.build(
        "cobertura",
        CoverageTotals(
            covered_lines=lines_covered,
            total_lines=lines_valid,
            covered_branches=branches_covered,
            total_branches=branches_valid,
        ),
        branch_tolerance=branch_tolerance,
    )


def parse_coverage_report(
    report_path: str | Path,
    report_format: str,
    repo_root: str | Path,
    *,
    report_cwd: str | Path | None = None,
    max_report_bytes: int = DEFAULT_MAX_REPORT_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
    max_locations: int = DEFAULT_MAX_LOCATIONS,
    branch_tolerance: int = 0,
) -> CoverageReport:
    """Dispatch to a supported parser; no format guessing or partial fallback."""
    formats = {
        "lcov": parse_lcov,
        "cobertura": parse_cobertura,
        "coverage.py-json": parse_coveragepy_json,
        "coveragepy-json": parse_coveragepy_json,
    }
    parser = formats.get(report_format.lower())
    if parser is None:
        raise ValueError(f"unsupported coverage report format {report_format!r}")
    return parser(
        report_path,
        repo_root,
        report_cwd=report_cwd,
        max_report_bytes=max_report_bytes,
        max_files=max_files,
        max_locations=max_locations,
        branch_tolerance=branch_tolerance,
    )


def coverage_report_to_evidence(
    report: CoverageReport, report_path: str | Path, repo_root: str | Path
) -> dict:
    """Convert parser output to the stable, JSON-ready AIR coverage section."""
    path = Path(report_path)
    root = Path(repo_root).resolve()
    try:
        display_path = path.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        display_path = path.name

    covered_branches = report.covered_branches
    missed_branches = report.missed_branches
    total_lines = report.covered_lines + report.missed_lines
    total_branches = (
        None
        if covered_branches is None or missed_branches is None
        else covered_branches + missed_branches
    )
    return {
        "format": report.format,
        "report_path": display_path,
        "files": [
            {
                "path": file.path,
                "covered_lines": list(file.covered_lines),
                "missed_lines": list(file.missed_lines),
                "covered_branches": file.covered_branches,
                "missed_branches": file.missed_branches,
            }
            for file in report.files
        ],
        "totals": {
            "covered_lines": report.covered_lines,
            "total_lines": total_lines,
            "line_percent": (
                round(report.covered_lines * 100 / total_lines, 2) if total_lines else 0.0
            ),
            "covered_branches": covered_branches,
            "total_branches": total_branches,
            "branch_percent": (
                round(covered_branches * 100 / total_branches, 2)
                if covered_branches is not None and total_branches
                else None
            ),
        },
        "reported_totals": {
            "covered_lines": report.reported_totals.covered_lines,
            "total_lines": report.reported_totals.total_lines,
            "covered_branches": report.reported_totals.covered_branches,
            "total_branches": report.reported_totals.total_branches,
        },
    }


__all__ = [
    "CONVENTIONAL_REPORT_PATHS",
    "CoverageFile",
    "CoverageReport",
    "CoverageReportError",
    "CoverageTotals",
    "coverage_report_to_evidence",
    "discover_coverage_reports",
    "infer_coverage_format",
    "normalize_source_path",
    "parse_coverage_report",
    "parse_coveragepy_json",
    "parse_cobertura",
    "parse_lcov",
]
