"""Import source-to-sink paths from SARIF without executing the producing tool."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote, urlparse

SCHEMA_VERSION = 1
FILE_NAME = "dataflow.json"
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_RESULTS = 100_000
MAX_HOPS = 2_000


class DataflowError(ValueError):
    pass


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
        candidate = Path(unquote(parsed.path))
        try:
            rel = candidate.resolve().relative_to(repo.resolve()).as_posix()
        except (ValueError, OSError):
            return None
    elif parsed.scheme:
        return None
    else:
        rel = unquote(uri.split("?", 1)[0].split("#", 1)[0]).replace("\\", "/")
        uri_base_id = artifact.get("uriBaseId")
        base = ((run or {}).get("originalUriBaseIds") or {}).get(uri_base_id, {}).get("uri") if uri_base_id else None
        if base:
            base_parsed = urlparse(base)
            if base_parsed.scheme == "file":
                try:
                    rel = (Path(unquote(base_parsed.path)) / rel).resolve().relative_to(repo.resolve()).as_posix()
                except (ValueError, OSError):
                    return None
        while rel.startswith("./"):
            rel = rel[2:]
        if not rel or rel.startswith("/") or any(part == ".." for part in rel.split("/")):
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
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DataflowError(f"cannot read SARIF: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("version") != "2.1.0" or not isinstance(raw.get("runs"), list):
        raise DataflowError("expected a SARIF 2.1.0 log with runs")
    paths, rejected, seen, tools = [], 0, 0, set()
    for run in raw["runs"]:
        if not isinstance(run, dict):
            continue
        driver = (run.get("tool") or {}).get("driver") or {}
        tool = str(driver.get("name") or "unknown")[:200]
        tools.add(tool)
        rules = {r.get("id"): r for r in driver.get("rules", []) if isinstance(r, dict) and r.get("id")}
        for result in run.get("results", []):
            if not isinstance(result, dict):
                continue
            seen += 1
            if seen > MAX_RESULTS:
                raise DataflowError("SARIF contains more than 100,000 results")
            rule_id = str(result.get("ruleId") or "unknown")[:500]
            rule = rules.get(rule_id, {})
            for flow in result.get("codeFlows", []):
                for hops in _thread_flows(flow, repo, run):
                    if len(hops) < 2:
                        rejected += 1
                        continue
                    short = rule.get("shortDescription") or {}
                    summary = result.get("message") or {}
                    paths.append({"tool": tool, "rule_id": rule_id,
                                  "rule_name": str(rule.get("name") or (short.get("text") if isinstance(short, dict) else "") or "")[:500],
                                  "level": result.get("level") if result.get("level") in {"error", "warning", "note", "none"} else "warning",
                                  "message": str((summary.get("text") if isinstance(summary, dict) else "") or "")[:2000],
                                  "source": hops[0], "hops": hops[1:-1], "sink": hops[-1],
                                  "confidence": "matched", "evidence_type": "static"})
    target = repo / ".aletheore" / FILE_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {"schema_version": SCHEMA_VERSION, "format": "SARIF 2.1.0 code flows",
                "tools": sorted(tools), "paths": paths,
                "coverage": {"results_seen": seen, "paths_imported": len(paths), "flows_without_two_repo_locations": rejected}}
    temp = target.with_suffix(".json.tmp")
    temp.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(target)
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
    data = load_dataflow(repo)
    if not target:
        return data
    needle = target.replace("\\", "/").casefold()
    matches = [row for row in data["paths"] if any(
        needle in (loc.get("file", "") + (":" + str(loc["line"]) if loc.get("line") else "")).casefold()
        for loc in [row.get("source", {}), *row.get("hops", []), row.get("sink", {})])]
    return {**data, "paths": matches, "query": target}
