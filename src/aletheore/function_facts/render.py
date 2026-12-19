"""Plain-text cards for functions. Deterministic: the same facts always render the same bytes.

A card says what it leaves out: capped lists end with a count, and calls that could not be resolved are named."""
from __future__ import annotations

from .model import FunctionFacts


def _call(c) -> str:
    args = c.args_text if len(c.args_text) <= 70 else c.args_text[:69] + "…"
    text = f"L{c.line} {c.callee_text}({args})"
    if c.resolved_file and c.resolved_name:
        text += f" -> {c.resolved_file}:{c.resolved_name}"
    return text


def render_function(f: FunctionFacts, budget_chars: int = 2000) -> str:
    omitted = dict(f.omitted)
    lines = [f"{f.qualified_name}  ({f.file}:{f.start_line}-{f.end_line})", f"  {f.signature}"]
    lines += [f"  {d}" for d in f.decorators]
    if f.docstring:
        lines.append(f"  doc: {f.docstring}")
    sections = (
        ("guards", [f"L{g.line} if {g.condition} -> {g.action}" for g in f.guards]),
        ("calls", [_call(c) for c in f.calls]),
        ("returns", [f"L{r.line} {r.text}" + (f" [status {r.status}]" if r.status else "") for r in f.returns]),
        ("raises", [f"L{r.line} {r.exc_type}" + (f" [status {r.status}]" if r.status else "") + (f" {r.message!r}" if r.message else "") for r in f.raises]),
        ("fields", [f"L{a.line} {a.mode} {a.target}" for a in f.fields]),
    )
    for kind, items in sections:
        if not items and kind not in omitted:
            continue
        lines.append(f"  {kind}:")
        lines += [f"    {item}" for item in items]
        if kind in omitted:
            lines.append(f"    …({omitted[kind]} more {kind} not shown)")
    if "unresolved_calls" in f.flags:
        lines.append("  note: some calls in this function could not be resolved to a definition")
    if "dynamic" in f.flags:
        lines.append("  note: this function uses dynamic dispatch or reflection; its callees are not fully known")
    if "partial_parse" in f.flags:
        lines.append("  note: part of this function did not parse; facts may be incomplete")
    text = "\n".join(lines)
    if len(text) > budget_chars:
        text = text[: budget_chars - 40].rsplit("\n", 1)[0] + "\n  …(card cut to fit the size budget)"
    return text


def _one_line(fn: FunctionFacts) -> str:
    doc = f" - {fn.docstring}" if fn.docstring else ""
    return f"{fn.qualified_name} ({fn.file}:{fn.start_line}-{fn.end_line}){doc}"


def _with_outcomes(fn: FunctionFacts) -> str:
    bits = [f"raises {x.exc_type}" + (f" [status {x.status}]" if x.status else "") + (f" {x.message!r}" if x.message else "") for x in fn.raises[:3]]
    bits += [f"returns{' [status ' + x.status + ']' if x.status else ''} {x.text[:50]}" for x in fn.returns[:1]]
    return _one_line(fn) + ("; " + "; ".join(bits) if bits else "")


def render_pack(question: str, repo, budget_tokens: int = 5000) -> str:
    """The evidence a model gets for one question: cards for the best-matching functions, laid out for the kind of
    question, within a size budget. Anything left out is counted at the end."""
    from . import retrieve

    functions = retrieve.load_functions(repo)
    if not functions:
        return "No function facts: not indexed yet, run aletheore scan."
    kind = retrieve.classify_question(question)
    budget = budget_tokens * 4
    found = retrieve.rank(question, repo, k=8)
    if not found:
        return f"Question kind: {kind}\nNo function matched the question's terms."
    lines = [f"Question kind: {kind}", "Evidence from static analysis of the code (no model wrote it):", ""]
    used = sum(len(x) + 1 for x in lines)
    by_key = {(f.file, f.qualified_name): f for f in functions}
    shown = 0

    def add(block: str) -> bool:
        nonlocal used
        if used + len(block) + 1 > budget:
            return False
        lines.append(block)
        used += len(block) + 1
        return True

    if kind == "navigation":
        for cand in found:
            if not add(_one_line(cand.function)):
                break
            shown += 1
    else:
        for i, cand in enumerate(found):
            room = min(2400 if i == 0 else 1400, max(budget - used - 1, 0))
            if room < 200 or not add(render_function(cand.function, room)):
                break
            shown += 1
            if i == 0 and kind in ("behavior", "route", "cross", "data"):
                callees = []
                for c in cand.function.calls:
                    target = by_key.get((c.resolved_file, c.resolved_name)) if c.resolved_name else None
                    if target is not None and target is not cand.function and _one_line(target) not in callees:
                        callees.append(_one_line(target))
                if callees:
                    add("  callees defined in this repository:\n" + "\n".join(f"    {x}" for x in callees[:8]))
                refs = retrieve.referenced_functions(cand.function, repo)
                if refs:
                    add("  handed on without a call here (dependencies, middleware, callbacks):\n" + "\n".join(f"    {_with_outcomes(x)}" for x in refs))
            if i == 0 and kind == "impact":
                callers = retrieve.callers_of(cand.function, repo)
                if callers:
                    add("  called by:\n" + "\n".join(f"    {f.qualified_name} ({f.file}:{f.start_line}) at L{line}" for f, line in callers[:12]))
                else:
                    add("  called by: no resolved callers in the index")
    if shown < len(found):
        lines.append(f"…({len(found) - shown} more matching functions not shown)")
    lines.append("Not checked: runtime values, dynamic dispatch, and any code the scan did not index.")
    return "\n".join(lines)
