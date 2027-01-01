"""Import source-to-sink paths from SARIF without executing the producing tool."""
from __future__ import annotations

import json
import os
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

SCHEMA_VERSION = 1
FILE_NAME = "dataflow.json"
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_RESULTS = 100_000
MAX_HOPS = 2_000
MAX_PATHS = 100_000
MAX_TOTAL_HOPS = 1_000_000  # across all paths: 100k paths of 2k hops each would be 200M locations


class DataflowError(ValueError):
    pass


def _file_uri_to_path(parsed) -> Path | None:
    """The local path of a file: URI. The host is ignored, and a path that names another machine is None: on Windows,
    resolving `//host/share` would connect to that host, and the report is untrusted input."""
    if parsed.path.startswith("//"):
        return None
    try:
        raw_path = url2pathname(parsed.path)  # also decodes the percent escapes
    except OSError:
        return None
    if not raw_path or raw_path.replace("\\", "/").startswith("//"):
        return None
    return Path(raw_path)


def _location(location: dict, repo: Path, run: dict | None = None) -> dict | None:
    physical = location.get("physicalLocation") or {}
    artifact = physical.get("artifactLocation") or {}
    uri = artifact.get("uri")
    if uri is None and isinstance(artifact.get("index"), int):
        artifacts = (run or {}).get("artifacts") or []
        index = artifact["index"]
        if 0 <= index < len(artifacts):
            artifact = artifacts[index].get("location") or {}
            uri = artifact.get("uri")
    if not isinstance(uri, str) or not uri:
        return None
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        candidate = _file_uri_to_path(parsed)
        if candidate is None:
            return None
        try:
            rel = candidate.resolve().relative_to(repo.resolve()).as_posix()
        except (ValueError, OSError):
            return None
    elif parsed.scheme:
        return None
    else:
        rel = unquote(uri.split("?", 1)[0].split("#", 1)[0]).replace("\\", "/")
        if rel.startswith("//"):
            return None
        uri_base_id = artifact.get("uriBaseId")
        base_entry = ((run or {}).get("originalUriBaseIds") or {}).get(uri_base_id) if uri_base_id else None
        base = base_entry.get("uri") if isinstance(base_entry, dict) else None
        if isinstance(base, str) and base:
            base_parsed = urlparse(base)
            base_text = unquote(base.split("?", 1)[0].split("#", 1)[0]).replace("\\", "/")
            is_drive = bool(re.match(r"[A-Za-z]:/", base_text))
            if base_parsed.scheme == "file":
                base_path = _file_uri_to_path(base_parsed)
                if base_path is None:
                    return None
                try:
                    rel = (base_path / rel).resolve().relative_to(repo.resolve()).as_posix()
                except (ValueError, OSError):
                    return None
            elif base_text.startswith("/") or is_drive:  # a plain absolute path, perhaps of the machine that wrote the report
                if not base_text.startswith("//") and (not is_drive or os.name == "nt"):
                    try:
                        rel = (Path(base_text) / rel).resolve().relative_to(repo.resolve()).as_posix()
                    except (ValueError, OSError):
                        pass
            elif not base_parsed.scheme and base_text.strip("/"):
                if rel.startswith("/"):  # already absolute, so the base does not apply
                    return None
                joined = f"{base_text.strip('/')}/{rel}"
                try:
                    (repo / joined).resolve().relative_to(repo.resolve())  # a link in the base can lead outside
                except (ValueError, OSError):
                    return None
                rel = posixpath.normpath(joined)
        while rel.startswith("./"):
            rel = rel[2:]
        if not rel or rel == "." or rel.startswith("/") or any(part == ".." for part in rel.split("/")):
            return None
    region = physical.get("region") or {}
    line = region.get("startLine")
    if not isinstance(line, int) or line < 1:
        line = None
    column = region.get("startColumn")
    return {"file": rel, "line": line, **({"column": column} if isinstance(column, int) and column > 0 else {})}


def _thread_flows(flow: dict, repo: Path, run: dict) -> list[list[dict]]:
    paths = []
    for thread in flow.get("threadFlows", []) if isinstance(flow, dict) else []:
        hops = []
        for item in thread.get("locations", []) if isinstance(thread, dict) else []:
            location = item.get("location") if isinstance(item, dict) else None
            location = location if isinstance(location, dict) else {}
            loc = _location(location, repo, run)
            if loc:
                message = location.get("message") or {}
                text = message.get("text", "") if isinstance(message, dict) else ""
                hops.append({**loc, "message": str(text)[:1000]})
            if len(hops) >= MAX_HOPS:
                break
        if hops:
            paths.append(hops)
    return paths


def import_sarif(path: str | Path, repo: str | Path) -> dict:
    path, repo = Path(path), Path(repo).resolve()
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise DataflowError("SARIF file exceeds 64 MiB")
        raw = json.loads(path.read_text(encoding="utf-8"))
    except DataflowError:
        raise
    except FileNotFoundError as exc:
        raise DataflowError(f"cannot read SARIF {path}: file not found") from exc
    except IsADirectoryError as exc:
        raise DataflowError(f"cannot read SARIF {path}: is a directory") from exc
    except PermissionError as exc:
        raise DataflowError(f"cannot read SARIF {path}: permission denied") from exc
    except OSError as exc:
        reason = exc.strerror or exc.__class__.__name__
        raise DataflowError(f"cannot read SARIF {path}: {reason}") from exc
    except UnicodeError as exc:
        raise DataflowError(f"cannot read SARIF {path}: invalid UTF-8") from exc
    except (ValueError, RecursionError) as exc:
        raise DataflowError(f"cannot read SARIF {path}: invalid JSON ({exc.__class__.__name__})") from exc
    try:
        return _import_parsed(raw, repo)
    except DataflowError:
        raise
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError, IndexError) as exc:
        raise DataflowError(f"the SARIF log has an unexpected shape ({exc.__class__.__name__})") from exc


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _import_parsed(raw, repo: Path) -> dict:
    if not isinstance(raw, dict) or raw.get("version") != "2.1.0" or not isinstance(raw.get("runs"), list):
        raise DataflowError("expected a SARIF 2.1.0 log with runs")
    paths, rejected, seen, tools = [], 0, 0, set()
    total_hops = 0
    for run in raw["runs"]:
        if not isinstance(run, dict):
            continue
        tool_obj = run.get("tool")
        driver = (tool_obj.get("driver") if isinstance(tool_obj, dict) else None) or {}
        if not isinstance(driver, dict):
            driver = {}
        tool = str(driver.get("name") or "unknown")[:200]
        tools.add(tool)
        rules = {r.get("id"): r for r in _list(driver.get("rules")) if isinstance(r, dict) and r.get("id")}
        for result in _list(run.get("results")):
            if not isinstance(result, dict):
                continue
            seen += 1
            if seen > MAX_RESULTS:
                raise DataflowError("SARIF contains more than 100,000 results")
            rule_id = str(result.get("ruleId") or "unknown")[:500]
            rule = rules.get(rule_id, {})
            for flow in _list(result.get("codeFlows")):
                for hops in _thread_flows(flow, repo, run):
                    if len(hops) < 2:
                        rejected += 1
                        continue
                    total_hops += len(hops)
                    if len(paths) >= MAX_PATHS or total_hops > MAX_TOTAL_HOPS:
                        raise DataflowError("SARIF code flows exceed the import limits")
                    short = rule.get("shortDescription") or {}
                    summary = result.get("message") or {}
                    paths.append({"tool": tool, "rule_id": rule_id,
                                  "rule_name": str(rule.get("name") or (short.get("text") if isinstance(short, dict) else "") or "")[:500],
                                  "level": result.get("level") if result.get("level") in {"error", "warning", "note", "none"} else "warning",
                                  "message": str((summary.get("text") if isinstance(summary, dict) else "") or "")[:2000],
                                  "source": hops[0], "hops": hops[1:-1], "sink": hops[-1],
                                  "confidence": "matched", "evidence_type": "static"})
    target = repo / ".aletheore" / FILE_NAME
    if target.parent.is_symlink() or (target.parent.exists() and not target.parent.is_dir()):
        raise DataflowError("the .aletheore folder is a link or not a folder; refusing to write through it")
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {"schema_version": SCHEMA_VERSION, "format": "SARIF 2.1.0 code flows",
                "tools": sorted(tools), "paths": paths,
                "coverage": {"results_seen": seen, "paths_imported": len(paths), "flows_without_two_repo_locations": rejected}}
    temp = target.with_name(f"{FILE_NAME}.{os.getpid()}.tmp")
    try:
        if target.is_symlink():
            raise DataflowError("the stored data-flow file is a link; refusing to replace it")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(document, indent=2, ensure_ascii=False) + "\n")
        temp.replace(target)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise DataflowError(f"cannot write data-flow evidence: {exc.__class__.__name__}") from exc
    return document


def load_dataflow(repo: str | Path) -> dict:
    path = Path(repo) / ".aletheore" / FILE_NAME
    if not path.is_file():
        return {"schema_version": SCHEMA_VERSION, "paths": [], "coverage": {"paths_imported": 0}}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DataflowError(f"cannot read stored data-flow evidence: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION or not isinstance(value.get("paths"), list):
        raise DataflowError("stored data-flow evidence has an unsupported format")
    return value


def query_dataflow(repo: str | Path, target: str | None = None) -> dict:
    repo = Path(repo).resolve()
    imported = load_dataflow(repo)
    imported_paths = imported.get("paths") if isinstance(imported.get("paths"), list) else []
    native_paths = []
    evidence_path = repo / ".aletheore" / "air.json"
    if evidence_path.exists():
        try:
            from aletheore.evidence import load_evidence

            evidence = load_evidence(repo)
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            raise DataflowError(f"cannot read scan data-flow evidence: {exc}") from exc
        static = ((evidence.get("security") or {}).get("static_analysis") or {})
        candidates = static.get("dataflow_paths") if isinstance(static, dict) else None
        if isinstance(candidates, list):
            native_paths = [
                {**row, "tool": "Aletheore", "origin": "scan_graph"}
                for row in candidates if isinstance(row, dict)
            ]
    imported_paths = [
        {**row, "tool": "Aletheore", "origin": "sarif_import"}
        for row in imported_paths if isinstance(row, dict)
    ]
    data = {
        **imported,
        "tools": ["Aletheore"] if native_paths or imported_paths else [],
        "origins": [
            *(["scan_graph"] if native_paths else []),
            *(["sarif_import"] if imported_paths else []),
        ],
        "coverage": {
            **(imported.get("coverage") if isinstance(imported.get("coverage"), dict) else {}),
            "scan_graph_paths": len(native_paths),
            "sarif_paths": len(imported_paths),
        },
        "paths": [*native_paths, *imported_paths],
    }
    if not target:
        return data
    needle = target.replace("\\", "/").casefold()
    file_needle, separator, line_text = needle.rpartition(":")
    line_number = int(line_text) if separator and line_text.isdigit() else None
    file_needle = file_needle if line_number is not None else needle

    def location_matches(location: dict) -> bool:
        path = location.get("file", "").replace("\\", "/").casefold()
        if file_needle not in path:
            return False
        return line_number is None or location.get("line") == line_number

    def row_matches(row: dict) -> bool:
        hops = row.get("hops") if isinstance(row.get("hops"), list) else []
        locations = [row.get("source"), *hops, row.get("sink")]
        return any(location_matches(loc) for loc in locations if isinstance(loc, dict))

    matches = [row for row in data["paths"] if isinstance(row, dict) and row_matches(row)]
    return {**data, "paths": matches, "query": target}
