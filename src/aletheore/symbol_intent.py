"""Connect current symbols to blame-grounded commits and explicit ADR references."""
from __future__ import annotations

import os
import re
import subprocess  # nosec B404 B603 - git with a fixed argv, no shell
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aletheore.git_exec import git_executable
from aletheore.repo_config import is_ignored

_MAX_SYMBOLS = 20_000
_MAX_FILES = 3000
_WORKERS = 8
_MAX_ADRS = 300
_MAX_ADR_BYTES = 512 * 1024
_MAX_FILE_BYTES = 2 * 1024 * 1024
_TIME_BUDGET_SECONDS = 60.0
_KINDS = {"classes": "class", "functions": "function"}
_BLAME_HEADER = re.compile(r"^(\^?[0-9a-f]{40,64})\s+\d+\s+(\d+)(?:\s+\d+)?$")
_ISSUE_NUMBER = re.compile(r"(?i)(?:\b(?:fix(?:es|ed)?|close[sd]?|resolve[sd]?)\s+)?#(\d+)\b")
_GITHUB_REF = re.compile(r"https?://github\.com/([^/\s]+)/([^/\s#]+)/issues/(\d+)(?:#issuecomment-\d+)?", re.I)
_GITHUB_PR = re.compile(r"https?://github\.com/([^/\s]+)/([^/\s#]+)/pull/(\d+)", re.I)


def _symbols(modules):
    rows = []
    for module in modules or []:
        path = module.get("path")
        if not isinstance(path, str):
            continue
        section = module.get("symbols") or {}
        for kind in ("classes", "functions"):
            for symbol in section.get(kind) or []:
                name, start, end = symbol.get("name"), symbol.get("start_line"), symbol.get("end_line")
                if (isinstance(name, str) and name and isinstance(start, int) and not isinstance(start, bool)
                        and isinstance(end, int) and not isinstance(end, bool)
                        and start > 0 and end >= start):
                    rows.append({"file": path, "symbol": name, "kind": _KINDS[kind], "start_line": start, "end_line": end})
                    if len(rows) >= _MAX_SYMBOLS:
                        return rows
    return rows


def _parse_blame(output: str) -> dict[int, dict]:
    lines = output.splitlines()
    by_line = {}
    i = 0
    while i < len(lines):
        match = _BLAME_HEADER.match(lines[i])
        if not match:
            i += 1
            continue
        sha, final_line = match.group(1).lstrip("^"), int(match.group(2))
        i += 1
        values = {}
        while i < len(lines) and not lines[i].startswith("\t"):
            if " " in lines[i]:
                key, value = lines[i].split(" ", 1)
                if key in {"summary", "committer-time"}:
                    values[key] = value
            elif lines[i] == "boundary":
                values["boundary"] = True
            i += 1
        if i < len(lines) and lines[i].startswith("\t"):
            if set(sha) != {"0"}:
                try:
                    committer_time = int(values.get("committer-time", "0") or 0)
                except ValueError:
                    committer_time = 0
                by_line[final_line] = {"commit": sha, "summary": values.get("summary", ""),
                                       "committer_time": committer_time,
                                       "boundary": bool(values.get("boundary"))}
            i += 1
    return by_line


def _commit_refs(summary: str, remote: str | None) -> list[dict]:
    refs = []
    for pattern, kind in ((_GITHUB_REF, "issue"), (_GITHUB_PR, "pull_request")):
        for match in pattern.finditer(summary):
            refs.append({"kind": kind, "number": int(match.group(3)), "url": match.group(0), "evidence_type": "history"})
    explicit_numbers = {r["number"] for r in refs}
    owner_repo = None
    if remote:
        match = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", remote)
        if match:
            owner_repo = match.group(1)
    for match in _ISSUE_NUMBER.finditer(summary):
        number = int(match.group(1))
        if match.group(1).startswith("0"):
            continue  # an issue number never starts with 0: this is a colour like #000000 or a counter
        if number not in explicit_numbers:
            row = {"kind": "tracker_reference", "number": number, "evidence_type": "history"}
            if owner_repo:
                row["url"] = f"https://github.com/{owner_repo}/issues/{number}"
            refs.append(row)
            explicit_numbers.add(number)
    return refs


def _is_shallow(repo: Path) -> bool:
    try:
        result = subprocess.run([git_executable(), "rev-parse", "--is-shallow-repository"], cwd=repo,  # nosec B404 B603 - git with a fixed argv, no shell
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


def _origin_remote(repo: Path) -> str | None:
    try:
        result = subprocess.run([git_executable(), "remote", "get-url", "origin"], cwd=repo,  # nosec B404 B603 - git with a fixed argv, no shell
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


def _adr_documents(repo: Path, ignored_paths=None) -> tuple[list[dict], dict]:
    documents, coverage = [], {"checked": 0, "skipped": []}
    patterns = ignored_paths or []
    skip_dirs = {".git", ".aletheore", "node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__", ".next"}
    roots = ("adr", "adrs", "docs/adr", "docs/adrs", "docs/architecture/decisions", "architecture/decisions",
             "doc/adr", "doc/adrs", "doc/architecture/decisions", "docs/decisions", "doc/decisions", "decisions",
             "docs/architecture-decisions", "architecture-decisions")
    for root_name in roots:
        root_path = repo / root_name
        if not root_path.is_dir() or root_path.is_symlink():
            continue
        for directory, dirnames, filenames in os.walk(root_path, followlinks=False):
            relative_dir = Path(directory).relative_to(repo).as_posix()
            dirnames[:] = [name for name in dirnames if name not in skip_dirs and not is_ignored(
                (relative_dir + "/" if relative_dir != "." else "") + name, patterns)]
            for filename in filenames:
                path = Path(directory) / filename
                rel = path.relative_to(repo).as_posix()
                if path.suffix.lower() not in {".md", ".markdown"}:
                    continue
                if path.is_symlink() or not path.is_file():  # a link could read a file outside the repository
                    coverage["skipped"].append({"path": rel, "reason": "not a regular file"})
                    continue
                if is_ignored(rel, patterns):
                    coverage["skipped"].append({"path": rel, "reason": "ignored by repository config"})
                    continue
                if len(documents) >= _MAX_ADRS:
                    coverage["skipped"].append({"reason": "ADR file cap reached"})
                    break
                try:
                    if path.stat().st_size > _MAX_ADR_BYTES:
                        coverage["skipped"].append({"path": rel, "reason": "file too large"})
                        continue
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    coverage["skipped"].append({"path": rel, "reason": "unreadable"})
                    continue
                heading = re.search(r"(?m)^#\s+(.+)$", text)
                documents.append({"path": rel, "id": path.stem, "title": heading.group(1).strip() if heading else path.stem,
                                  "text": text[:_MAX_ADR_BYTES]})
    coverage["checked"] = len(documents)
    return documents, coverage


def _recent_activity(repo: Path) -> dict[str, int]:
    """Commits per file over the last year: the files people are changing now are the ones whose history matters."""
    try:
        result = subprocess.run([git_executable(), "-c", "core.quotepath=off", "log", "--since=1 year ago", "-n", "5000", "--name-only",  # nosec B404 B603 - git with a fixed argv, no shell
                                 "--relative", "--pretty=format:"],
                                cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    counts: dict[str, int] = {}
    for line in result.stdout.splitlines():
        if line:
            counts[line] = counts.get(line, 0) + 1
    return counts


def _blame_file(repo: Path, rel: str, rows: list[dict], started: float):
    """Blame the symbol ranges of one file. Returns (path, line map, checked, skip reason or None)."""
    remaining = _TIME_BUDGET_SECONDS - (time.monotonic() - started)
    if remaining <= 0:
        return rel, {}, False, "history analysis time limit reached"
    try:
        if (repo / rel).stat().st_size > _MAX_FILE_BYTES:
            return rel, {}, False, "source file too large"
    except OSError:
        return rel, {}, False, "source file unavailable"
    merged = []
    for start, end in sorted((max(1, row["start_line"]), max(1, row["end_line"])) for row in rows):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    line_map = {}
    for offset in range(0, len(merged), 100):
        remaining = _TIME_BUDGET_SECONDS - (time.monotonic() - started)
        if remaining <= 0:
            return rel, line_map, True, "history analysis time limit reached"
        args = [git_executable(), "blame", "--line-porcelain"]
        for start, end in merged[offset:offset + 100]:
            args.extend(["-L", f"{start},{end}"])
        args.extend(["--", rel])
        try:
            result = subprocess.run(args, cwd=repo, capture_output=True, text=True,  # nosec B404 B603 - git with a fixed argv, no shell
                                    encoding="utf-8", errors="replace", timeout=min(5.0, remaining), check=False)
        except (OSError, subprocess.TimeoutExpired):
            return rel, line_map, True, "git blame failed or timed out"
        if result.returncode != 0:
            return rel, line_map, True, "git blame failed or timed out"
        line_map.update(_parse_blame(result.stdout))
    return rel, line_map, True, None


def build_symbol_intent(repo: Path, modules: list[dict], *, ignored_paths=None,
                        enabled: bool = True, remote: str | None = None,
                        disabled_reason: str = "git history scan disabled") -> dict:
    if not enabled:
        return {"checked": False, "reason": disabled_reason, "symbols": [],
                "coverage": {"symbols_total": 0, "symbols_blame_mapped": 0, "files_blame_checked": 0}}
    started = time.monotonic()
    if remote is None:
        remote = _origin_remote(repo)
    shallow = _is_shallow(repo)
    boundary_lines = 0
    activity = _recent_activity(repo)
    modules = sorted(modules or [], key=lambda m: (-activity.get(m.get("path"), 0), str(m.get("path"))))  # the caps below then keep the files in active use
    symbols = _symbols(modules)
    symbols_truncated = sum(len((module.get("symbols") or {}).get("classes") or []) +
                            len((module.get("symbols") or {}).get("functions") or []) for module in modules or []) > len(symbols)
    by_file = defaultdict(list)
    for row in symbols:
        by_file[row["file"]].append(row)
    blame_maps, skipped, files_checked = {}, [], 0
    all_files = sorted(by_file.items(), key=lambda item: (-activity.get(item[0], 0), item[0]))
    selected = all_files[:_MAX_FILES]
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        for rel, line_map, checked, reason in pool.map(lambda item: _blame_file(repo, item[0], item[1], started), selected):
            if reason:
                skipped.append({"path": rel, "reason": reason})
            if checked:
                files_checked += 1
                blame_maps[rel] = line_map
    if len(all_files) > _MAX_FILES:
        skipped.append({"reason": "file cap reached", "files_omitted": len(all_files) - _MAX_FILES})

    adrs, adr_coverage = _adr_documents(repo, ignored_paths)
    output, mapped = [], 0
    for symbol in symbols:
        counts = Counter()
        details = {}
        line_map = blame_maps.get(symbol["file"], {})
        for line in range(symbol["start_line"], symbol["end_line"] + 1):
            data = line_map.get(line)
            if data and shallow and data.get("boundary"):
                boundary_lines += 1  # a shallow clone's oldest commit owns every older line: it says nothing about who wrote it
                continue
            if data:
                counts[data["commit"]] += 1
                details[data["commit"]] = data
        commits = []
        for sha, count in sorted(counts.items(), key=lambda item: (-item[1], -details[item[0]]["committer_time"]))[:3]:
            info = details[sha]
            commits.append({"sha": sha, "lines": count, "summary": info["summary"],
                            "references": _commit_refs(info["summary"], remote), "evidence_type": "history",
                            "confidence": "exact"})
        if commits:
            mapped += 1
        decisions = []
        for adr in adrs:
            name = symbol["symbol"]
            # a plain substring test first: the word-boundary regex only runs on documents that contain the text at all
            explicit_symbol = len(name) >= 5 and name in adr["text"] and re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", adr["text"])
            explicit_file = symbol["file"] in adr["text"] and re.search(rf"(?<![\w/]){re.escape(symbol['file'])}(?![\w])", adr["text"])
            if explicit_symbol or explicit_file:
                decisions.append({"id": adr["id"], "title": adr["title"], "path": adr["path"],
                                  "evidence_type": "doc", "confidence": "explicit" if explicit_symbol else "inferred"})
        if commits or decisions:
            output.append({**symbol, "commits": commits, "decisions": decisions})
    return {"checked": True, "symbols": output,
            "coverage": {"symbols_total": len(symbols), "symbols_total_is_lower_bound": symbols_truncated,
                         "symbols_with_links": len(output),
                         "symbols_blame_mapped": mapped, "files_blame_checked": files_checked,
                         "files_skipped": skipped, "adr_files_checked": adr_coverage["checked"],
                         "adr_files_skipped": adr_coverage["skipped"],
                         "symbols_truncated": len(symbols) >= _MAX_SYMBOLS,
                         "shallow_history": shallow, "boundary_lines_skipped": boundary_lines,
                         "time_limited": time.monotonic() - started >= _TIME_BUDGET_SECONDS}}
