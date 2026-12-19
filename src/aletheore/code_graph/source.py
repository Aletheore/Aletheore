"""Where a command reads call edges from: the code graph index when it describes the same scan, else `air.json`."""
from __future__ import annotations

import os
from pathlib import Path

from .store import CodeGraphUnavailable, SQLiteCodeGraphStore, default_code_graph_path


def call_edges_for(evidence: dict, repo_path: Path, target_paths: list[str]) -> tuple[dict, list[dict] | None, str]:
    """(call-graph summary, edges into `target_paths` or None, "index" | "evidence").

    The index is used only when it was written by the very scan the evidence came from (same scan time), so a command
    never mixes two scans. With `ALETHEORE_NO_CODE_GRAPH_READS` set, or on any problem reading it, the evidence's own
    call-graph section is returned and the caller reads its edges as before."""
    air = (evidence.get("repository") or {}).get("call_graph") or {}
    if os.environ.get("ALETHEORE_NO_CODE_GRAPH_READS"):
        return air, None, "evidence"
    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo_path), read_only=True)
    except CodeGraphUnavailable:
        return air, None, "evidence"
    try:
        with store.snapshot():
            meta = store.meta()
            if meta is None or not evidence.get("scanned_at") or meta.scanned_at != evidence["scanned_at"]:
                return air, None, "evidence"
            summary = meta.call_summary
            if not summary.get("checked"):
                return air, None, "evidence"
            return summary, store.call_edges_into_files(sorted(set(target_paths))), "index"
    except Exception:  # noqa: BLE001 - an unreadable index means: read air.json, as before
        return air, None, "evidence"
    finally:
        store.close()


def ref_edges_for(evidence: dict, repo_path: Path, target_paths: list[str]) -> list[dict] | None:
    """The reference edges (inherits, type_ref, value_ref) into `target_paths`, or None when the index cannot answer for
    this very scan. References live only in the index; `air.json` has none, so None means "not known", never "none"."""
    if os.environ.get("ALETHEORE_NO_CODE_GRAPH_READS"):
        return None
    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo_path), read_only=True)
    except CodeGraphUnavailable:
        return None
    try:
        with store.snapshot():
            meta = store.meta()
            if meta is None or not evidence.get("scanned_at") or meta.scanned_at != evidence["scanned_at"]:
                return None
            if not store.ref_summary():
                return None   # written before references were stored
            return store.ref_edges_into_files(sorted(set(target_paths)))
    except Exception:  # noqa: BLE001 - an unreadable index means: no references, as before
        return None
    finally:
        store.close()


def evidence_on_index(evidence: dict, repo_path: Path, calls: bool = False, sections: bool = False) -> dict:
    """The evidence with every module's `imports` and `imported_by` (and the dependency graph's edges) read from the index,
    when the index was written by this very scan. Otherwise the evidence itself, untouched. Commands that walk imports
    call this once and then read the evidence as they always did. With `calls=True` the call-graph section is rebuilt from
    the index too (every edge, in the evidence's order); it costs decoding the edges, so only commands that walk calls ask.
    With `sections=True` the stored sections come from the index too, and the architecture sections are computed from the
    index's import edges (see `architecture_from_index`)."""
    if os.environ.get("ALETHEORE_NO_CODE_GRAPH_READS"):
        return evidence
    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo_path), read_only=True)
    except CodeGraphUnavailable:
        return evidence
    try:
        with store.snapshot():
            meta = store.meta()
            if meta is None or not evidence.get("scanned_at") or meta.scanned_at != evidence["scanned_at"]:
                return evidence
            graph = store.import_graph()
            call_section = store.call_graph_section() if calls else None
            fact_sections = store.facts_sections() if sections else {}
            architecture = store.architecture() if sections else None
    except Exception:  # noqa: BLE001 - an unreadable index means: use the evidence, as before
        return evidence
    finally:
        store.close()
    repo = dict(evidence.get("repository") or {})
    modules = []
    for m in repo.get("modules") or []:
        g = graph.get(m.get("path"), {"imports": [], "imported_by": []})
        modules.append(dict(m, imports=list(g["imports"]), imported_by=list(g["imported_by"])))
    repo["modules"] = modules
    dep = dict(repo.get("dependency_graph") or {})
    if dep:
        dep["edges"] = [[m["path"], t] for m in modules for t in m["imports"]]
    repo["dependency_graph"] = dep
    if call_section:
        repo["call_graph"] = call_section
    out = dict(evidence, repository=repo)
    for name, section in fact_sections.items():
        top, key = name.split(".")
        if top == "repository":
            repo[key] = section
        else:
            out[top] = dict(out.get(top) or {}, **{key: section})
    if architecture and dep.get("nodes") is not None:
        out["architecture"] = dict(out.get("architecture") or {}, **architecture_from_index(dep, architecture))
    return out


ARCHITECTURE_SECTIONS = ("clusters", "cross_cluster_edges", "layer_violations")


def architecture_from_index(dependency_graph: dict, stored: dict, use_cache: bool = True) -> dict:
    """The architecture sections for a module graph whose edges came from the index, computed from the inputs the index
    stores (`SQLiteCodeGraphStore.architecture`). The sections the scan computed are reused only while the fingerprint
    of the graph and the inputs still matches theirs, so they cannot go stale if the index's edges change without a full
    scan; otherwise, or with `use_cache=False`, they are computed again by the same function the scan uses."""
    from aletheore.architecture import analyze_architecture, architecture_fingerprint

    inputs = stored["inputs"]
    if use_cache and all(k in stored for k in ARCHITECTURE_SECTIONS) and \
            stored.get("fingerprint") == architecture_fingerprint(dependency_graph, inputs):
        return {k: stored[k] for k in ARCHITECTURE_SECTIONS}
    return analyze_architecture(dependency_graph, inputs)


def with_call_graph_on_index(evidence: dict, repo_path: Path) -> dict:
    """The evidence with its call-graph section rebuilt from the index, when the index was written by this very scan;
    otherwise the evidence itself, untouched. The lazy half of `evidence_on_index(..., calls=True)`: a reader that already
    holds the index-built evidence asks for the call graph only when a tool walks calls, so the others skip decoding the
    edges. Same rules as `evidence_on_index` (same-scan check, kill switch, any read problem means the evidence as is)."""
    if os.environ.get("ALETHEORE_NO_CODE_GRAPH_READS"):
        return evidence
    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo_path), read_only=True)
    except CodeGraphUnavailable:
        return evidence
    try:
        with store.snapshot():
            meta = store.meta()
            if meta is None or not evidence.get("scanned_at") or meta.scanned_at != evidence["scanned_at"]:
                return evidence
            call_section = store.call_graph_section()
    except Exception:  # noqa: BLE001 - an unreadable index means: use the evidence, as before
        return evidence
    finally:
        store.close()
    if not call_section:
        return evidence
    return dict(evidence, repository=dict(evidence.get("repository") or {}, call_graph=call_section))
