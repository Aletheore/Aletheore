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


@dataclass
class CodeGraphRows:
    files: dict[str, tuple[str, str]] = field(default_factory=dict)  # path -> (language, fingerprint)
    symbols: list[SymbolRow] = field(default_factory=list)
    edges: list[EdgeRow] = field(default_factory=list)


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
