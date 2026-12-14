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
)
FACTS_MARKER = "__facts__"


def _path_of(item: object) -> str | None:
    if not isinstance(item, dict):
        return None
    p = item.get("file") or item.get("path")
    return p if isinstance(p, str) and p else None


def _is_fact_list(value: object) -> bool:
    return isinstance(value, list) and all(_path_of(i) for i in value)


def extract(sections: dict[str, dict]) -> tuple[list[tuple[FactRow, str]], dict[str, dict]]:
    """([(fact, field)...], summaries). Facts carry no symbol link yet; the builder adds it from the symbol table."""
    facts: list[tuple[FactRow, str]] = []
    summaries: dict[str, dict] = {}
    for name in FACT_SECTIONS:
        section = sections.get(name)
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


def rebuild_sections(summaries: dict[str, dict], fact_rows: list[tuple[str, int, str]]) -> dict[str, dict]:
    """Sections as the scan wrote them. `fact_rows` are (kind, ordinal, data json) for every stored fact."""
    by_kind: dict[str, list[tuple[int, str]]] = {}
    for kind, ordinal, data in fact_rows:
        by_kind.setdefault(kind, []).append((ordinal, data))
    out: dict[str, dict] = {}
    for name, summary in summaries.items():
        section = {}
        for field, value in summary.items():
            if value == FACTS_MARKER:
                section[field] = [json.loads(d) for _o, d in sorted(by_kind.get(f"{name}.{field}", []))]
            else:
                section[field] = value
        out[name] = section
    return out
