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
