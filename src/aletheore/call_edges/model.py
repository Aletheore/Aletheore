from __future__ import annotations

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
    external: int = 0        # no edge because the target is provably outside the repo (non-repo import, builtin, external type)

    def add(self, edge: CallEdge) -> None:
        self.edges.add(edge)

    def miss(self, external: bool = False) -> None:
        """Record a call site that produced no edge. `external` only when the target is provably outside the repo
        (a non-repo import, a builtin, or a receiver whose declared type is not in the repo)."""
        if external:
            self.external += 1
        else:
            self.unresolved += 1
