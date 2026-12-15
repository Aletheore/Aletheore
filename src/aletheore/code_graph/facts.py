"""Scan sections that are lists of findings or sites, kept in the index as facts attached to a file (and a symbol).

One rule for all of them, so a new section is a line in `FACT_SECTIONS`, not a new table: every list field whose items all
name a file (`file` or `path`) becomes one fact per item, in the list's order; every other field stays in a small summary
next to the index. `rebuild_sections` puts a section back together exactly as the scan wrote it.
"""
from __future__ import annotations

import json

from .model import FactRow

FACT_SECTIONS = (
    "repository.api_endpoints",
    "repository.error_handling",
    "repository.dead_code",
    "security.secrets",
    "security.static_analysis",
    "git.hotspots",
    "git.high_risk_files",
    "git.file_ownership",
)
# sections that are one list of path-bearing items, or a dict keyed by path (the key is the path)
LIST_SECTIONS = frozenset({"git.hotspots", "git.high_risk_files"})
KEYED_SECTIONS = frozenset({"git.file_ownership"})
# Sections with nothing to hang on a file or symbol (derived architecture, package-level findings, deployment files, schema):
# stored whole in the index, exactly as the scan wrote them, so one reader serves every tool.
WHOLE_SECTIONS = (
    "repository.database",
    "repository.infrastructure",
    "repository.environment_variables",
    "repository.http_clients",
    "security.dependency_vulnerabilities",
    "security.dependency_licenses",
    "architecture.clusters",
    "architecture.cross_cluster_edges",
    "architecture.layer_violations",
)
FACTS_MARKER = "__facts__"


def whole_sections(sections: dict[str, object]) -> dict[str, object]:
    """The whole-stored sections this scan wrote (absent or None ones are not invented)."""
    return {name: sections[name] for name in WHOLE_SECTIONS if sections.get(name) is not None}


def _path_of(item: object) -> str | None:
    if not isinstance(item, dict):
        return None
    p = item.get("file") or item.get("path")
    return p if isinstance(p, str) and p else None


def _is_fact_list(value: object) -> bool:
    return isinstance(value, list) and all(_path_of(i) for i in value)


def extract(sections: dict[str, object]) -> tuple[list[tuple[FactRow, str]], dict[str, dict]]:
    """([(fact, field)...], summaries). Facts carry no symbol link yet; the builder adds it from the symbol table."""
    facts: list[tuple[FactRow, str]] = []
    summaries: dict[str, dict] = {}
    for name in FACT_SECTIONS:
        section = sections.get(name)
        if name in LIST_SECTIONS and isinstance(section, list) and _is_fact_list(section):
            summaries[name] = {"__list__": FACTS_MARKER}
            for ordinal, item in enumerate(section):
                line = item.get("line") if isinstance(item.get("line"), int) else 0
                facts.append((FactRow(_path_of(item) or "", name, ordinal, line, "", None, json.dumps(item)), "__list__"))
            continue
        if name in KEYED_SECTIONS and isinstance(section, dict):
            summaries[name] = {"__keyed__": FACTS_MARKER}
            for ordinal, (path, value) in enumerate(section.items()):
                facts.append((FactRow(path, name, ordinal, 0, "", None, json.dumps(value)), "__keyed__"))
            continue
        if not isinstance(section, dict):
            continue
        summary: dict = {}
        for field, value in section.items():
            if _is_fact_list(value) and isinstance(value, list):
                summary[field] = FACTS_MARKER
                for ordinal, item in enumerate(value):
                    line = item.get("line") if isinstance(item.get("line"), int) else 0
                    label = item.get("name") or item.get("error_type") or item.get("pattern") or item.get("rule") or ""
                    facts.append((FactRow(_path_of(item) or "", f"{name}.{field}", ordinal, line, str(label), None, json.dumps(item)), field))
            else:
                summary[field] = value
        summaries[name] = summary
    return facts, summaries


def rebuild_sections(summaries: dict[str, dict], fact_rows: list[tuple[str, int, str, str]]) -> dict[str, object]:
    """Sections as the scan wrote them. `fact_rows` are (kind, ordinal, data json, path) for every stored fact."""
    by_kind: dict[str, list[tuple[int, str, str]]] = {}
    for kind, ordinal, data, path in fact_rows:
        by_kind.setdefault(kind, []).append((ordinal, data, path))
    out: dict[str, object] = {}
    for name, summary in summaries.items():
        if "__list__" in summary:
            out[name] = [json.loads(d) for _o, d, _p in sorted(by_kind.get(name, []))]
            continue
        if "__keyed__" in summary:
            out[name] = {p: json.loads(d) for _o, d, p in sorted(by_kind.get(name, []))}
            continue
        section = {}
        for field, value in summary.items():
            if value == FACTS_MARKER:
                section[field] = [json.loads(d) for _o, d, _p in sorted(by_kind.get(f"{name}.{field}", []))]
            else:
                section[field] = value
        out[name] = section
    return out
