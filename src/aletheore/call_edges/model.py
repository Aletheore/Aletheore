from __future__ import annotations

import contextvars
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CallEdge:
    caller_file: str
    caller: str          # qualified name inside the file, e.g. "Class.method" or "func"
    line: int            # 1-based line of the call expression
    callee_file: str
    callee: str          # qualified name inside callee_file
    confidence: str      # "resolved" | "inferred"
    callee_line: int = 0 # 1-based line where the callee is defined
    col: int = 0         # 0-based column of the callee name at the call site


@dataclass
class CallGraph:
    edges: set[CallEdge] = field(default_factory=set)
    call_sites: int = 0      # call expressions seen inside a caller; == edges + external + unresolved (an edge may be shared by sites)
    unresolved: int = 0      # no edge and not provably external: ambiguous, untyped, dynamic
    failed_languages: list[str] = field(default_factory=list)  # languages whose extraction raised: their edges are missing
    external: int = 0        # no edge because the target is provably outside the repo (non-repo import, builtin, external type)
    # Per extractor language (`typescript` covers JavaScript): call_sites, edges, external, unresolved. A language whose
    # extraction raised has no row, and is in failed_languages instead.
    by_language: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, edge: CallEdge) -> None:
        self.edges.add(edge)

    def miss(self, external: bool = False) -> None:
        """Record a call site that produced no edge. `external` only when the target is provably outside the repo
        (a non-repo import, a builtin, or a receiver whose declared type is not in the repo)."""
        if external:
            self.external += 1
        else:
            self.unresolved += 1


# Paths the scan was told to ignore (.aletheore.json `ignored_paths`); set for the duration of one build_call_graph call.
# A ContextVar, not a module global, so overlapping builds in different threads cannot reset each other's value.
IGNORED_PATHS: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("call_edges_ignored_paths", default=None)


def source_files(repo, suffixes) -> list:
    from ..scanner import graph as _g

    return sorted(p for p in _g._iter_source_files(repo, IGNORED_PATHS.get()) if p.suffix in suffixes)
