"""Attach resolved callees to the calls in function facts, using the call-graph edges the scan already built.

An edge is matched to a call by file, line and column of the callee name, falling back to file, line and name when the
columns disagree. A call with no edge is `external` when its name is defined nowhere in the repository (a library or
builtin), otherwise `unresolved` (ambiguous, dynamic, untyped): the function is then flagged `unresolved_calls`."""
from __future__ import annotations

import re
from dataclasses import replace

from aletheore.call_edges.model import CallGraph

from .model import Call, FileFacts, FunctionFacts

_LAST = re.compile(r"[A-Za-z_$][\w$]*$")


def _last(name: str) -> str:
    m = _LAST.search(name.rstrip("!"))        # a Rust macro is defined under its bare name
    return m.group() if m else name


def _defined_names(files: list[FileFacts]) -> set[str]:
    names: set[str] = set()
    for f in files:
        for fn in f.functions:
            parts = fn.qualified_name.split(".")
            names.add(parts[-1])
            names.update(p for p in parts[:-1] if not p.startswith("<"))   # class names make constructors resolvable
    return names


def attach_callees(files: list[FileFacts], graph: CallGraph) -> list[FileFacts]:
    exact: dict[tuple[str, int, int], list] = {}
    by_name: dict[tuple[str, int, str], list] = {}
    for e in graph.edges:
        exact.setdefault((e.caller_file, e.line, e.col), []).append(e)
        by_name.setdefault((e.caller_file, e.line, _last(e.callee)), []).append(e)
    defined = _defined_names(files)

    out: list[FileFacts] = []
    for f in files:
        fns: list[FunctionFacts] = []
        for fn in f.functions:
            calls: list[Call] = []
            unresolved = False
            for c in fn.calls:
                cands = exact.get((fn.file, c.line, c.col)) or by_name.get((fn.file, c.line, _last(c.callee_text).removeprefix("new ")))
                if cands:
                    e = sorted(cands, key=lambda x: (x.confidence != "resolved", x.callee_file, x.callee))[0]
                    calls.append(replace(c, resolved_file=e.callee_file, resolved_name=e.callee, confidence=e.confidence))
                elif _last(c.callee_text) in defined:
                    calls.append(replace(c, resolved_file=None, resolved_name=None, confidence="unresolved"))
                    unresolved = True
                else:
                    calls.append(replace(c, resolved_file=None, resolved_name=None, confidence="external"))
            flags = tuple(x for x in fn.flags if x != "unresolved_calls") + (("unresolved_calls",) if unresolved else ())
            fns.append(replace(fn, calls=tuple(calls), flags=flags))
        out.append(replace(f, functions=tuple(fns)))
    return out
