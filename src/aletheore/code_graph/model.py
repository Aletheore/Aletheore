"""Rows of the code graph index."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SymbolRow:
    id: str            # "path::Qualified.name" (a "@line" suffix when two definitions share one)
    path: str
    name: str
    qualname: str
    kind: str          # "function" | "class" | "module"
    start_line: int
    end_line: int
    is_public: bool


@dataclass(frozen=True)
class EdgeRow:
    src_id: str
    dst_id: str | None  # None when the target is not a stored symbol; dst_path/dst_name keep what it pointed at
    dst_path: str
    dst_name: str
    kind: str           # "calls" now; reserved: imports, inherits, annotates, references
    confidence: str     # "resolved" | "inferred" | "exact"
    line: int
    col: int
    src_name: str = ""   # the caller's name as the call graph recorded it ("Class.method", "<module>")
    dst_line: int = 0     # the line the callee is defined at, as the call graph recorded it


@dataclass(frozen=True)
class FactRow:
    path: str
    kind: str            # "<section>.<field>", e.g. "repository.error_handling.raise_sites"
    ordinal: int         # position in the scan's list, so the list can be put back in order
    line: int
    name: str
    symbol_id: str | None  # the function or class the fact sits inside, when there is one
    data: str            # the item as the scan wrote it, JSON


@dataclass
class CodeGraphRows:
    files: dict[str, tuple[str, str]] = field(default_factory=dict)  # path -> (language, fingerprint)
    symbols: list[SymbolRow] = field(default_factory=list)
    edges: list[EdgeRow] = field(default_factory=list)
    facts: list[FactRow] = field(default_factory=list)
    fact_summaries: dict = field(default_factory=dict)
    whole: dict = field(default_factory=dict)  # section name -> the section as the scan wrote it
    # the architecture inputs (architecture.architecture_inputs), their fingerprint and the sections the scan computed
    # from them: a reader recomputes the sections from the index's import edges unless the fingerprint still matches
    architecture: dict = field(default_factory=dict)
    # reference edges (inherits, type_ref, value_ref): totals by kind and per extractor language (sites looked at, refs,
    # external, unresolved), kept apart from the call summary so nothing that reads calls changes
    ref_summary: dict = field(default_factory=dict)
    facts_provided: bool = False  # True when the caller handed over the facts (even none): only then are stored facts replaced

    def __post_init__(self) -> None:
        if self.facts or self.fact_summaries or self.whole or self.architecture or self.ref_summary:
            self.facts_provided = True


@dataclass(frozen=True)
class GraphMeta:
    scanned_at: str
    head_sha: str | None
    evidence_version: str
    call_graph_version: int
    call_summary: dict = field(default_factory=dict)  # the call-graph section without files and edges


@dataclass(frozen=True)
class ApplyResult:
    files_written: int
    files_deleted: int
    edges: int
