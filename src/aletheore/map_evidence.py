"""Flat lists of the scan's findings and endpoints, each tied to the map subsystem that owns its file, for the
dashboard's Findings and Endpoints pages. Everything appears as Aletheore's own: no underlying scanner name, no
vendor rule id and no tool field is ever copied across."""

from __future__ import annotations

from aletheore.map_model import assign_nodes

_SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "info": 3, None: 4}


def findings_list(evidence: dict) -> list[dict]:
    owner = assign_nodes(evidence, include_tests=True)
    security = evidence.get("security") or {}
    items: list[dict] = []
    for f in (security.get("secrets") or {}).get("findings") or []:
        if f.get("likely_placeholder") or f.get("accepted") or not f.get("path"):
            continue
        items.append({"kind": "secret", "severity": "critical", "title": f"Possible secret: {f.get('pattern') or 'secret'}",
                      "path": f["path"], "line": f.get("line"), "node": owner.get(f["path"])})
    for f in (security.get("static_analysis") or {}).get("findings") or []:
        if not f.get("path"):
            continue
        items.append({"kind": "code", "severity": f.get("severity"), "title": f.get("message") or f.get("type") or "finding",
                      "path": f["path"], "line": f.get("line"), "node": owner.get(f["path"])})
    for f in (security.get("dependency_vulnerabilities") or {}).get("findings") or []:
        items.append({"kind": "dependency", "severity": None,
                      "title": f"{f.get('package')} {f.get('installed_version') or ''}: {f.get('summary') or 'known vulnerability'}".strip(),
                      "path": None, "line": None, "node": None, "reference": f.get("advisory_id")})
    items.sort(key=lambda i: (_SEVERITY_ORDER.get(i["severity"], 4), i["kind"], i["path"] or "", i["line"] or 0))
    return items


def endpoints_list(evidence: dict) -> dict:
    block = (evidence.get("repository") or {}).get("api_endpoints") or {}
    if not block.get("checked", True):
        return {"checked": False, "endpoints": []}
    owner = assign_nodes(evidence, include_tests=True)
    rows = []
    for e in block.get("endpoints") or []:
        if e.get("is_test"):
            continue
        if not e.get("file"):
            continue
        rows.append({"method": e.get("method") or "", "path": e.get("path") or "", "handler": e.get("handler") or "",
                     "file": e["file"], "line": e.get("line"), "node": owner.get(e["file"]),
                     "confidence": "exact" if e.get("handler") else "unresolved"})
    rows.sort(key=lambda r: (r["path"], r["method"]))
    return {"checked": True, "endpoints": rows}
