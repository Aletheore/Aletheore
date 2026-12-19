"""Plain-text cards for functions. Deterministic: the same facts always render the same bytes.

A card says what it leaves out: capped lists end with a count, and calls that could not be resolved are named."""
from __future__ import annotations

import json
import re

from .model import FunctionFacts


def _call(c) -> str:
    args = c.args_text if len(c.args_text) <= 70 else c.args_text[:69] + "…"
    text = f"L{c.line} {c.callee_text}({args})"
    if c.resolved_file and c.resolved_name:
        text += f" -> {c.resolved_file}:{c.resolved_name}"
    return text


_CLAUSE = re.compile(r"^(catch|except|rescue|when|match|case|default)\b")


def _guard_head(condition: str) -> str:
    """`if <condition>` for a branch; a catch, except, rescue, when or match clause already reads as one."""
    return condition if _CLAUSE.match(condition) else f"if {condition}"


def render_function(f: FunctionFacts, budget_chars: int = 2000) -> str:
    omitted = dict(f.omitted)
    lines = [f"{f.qualified_name}  ({f.file}:{f.start_line}-{f.end_line})", f"  {f.signature}"]
    lines += [f"  {d}" for d in f.decorators]
    if f.docstring:
        lines.append(f"  doc: {f.docstring}")
    sections = (
        ("guards", [f"L{g.line} {_guard_head(g.condition)} -> {g.action}" for g in f.guards]),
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

    wants_tables = bool(re.search(r"\b(tables?|migrations?|schema|columns?|foreign keys?|primary keys?|triggers?|constraints?|database)\b", question, re.I))
    strong_route = kind in ("route", "cross") or bool(re.search(r"(?:^|\s)/[\w{:]", question))
    if strong_route and kind != "navigation":
        from . import route_cards

        routes = retrieve.rank_routes(question, repo, k=3 if kind in ("route", "cross") else 2, min_score=2.0 if kind in ("route", "cross") else 8.0)
        if routes:
            block = "ROUTES (endpoint scan joined to handler facts):\n" + "\n".join(route_cards.render_route_card(c) for c in routes)
            if add(block[: max(budget - used - 1, 0)]):
                shown += 1
        if kind == "cross":
            services = retrieve.rank_services(question, repo, k=4)
            if services:
                add("CLIENT CALLS (frontend or service call sites and the route each reaches):\n" + "\n".join(route_cards.render_service_card(x) for x in services))
    if kind == "data" or wants_tables:
        card = schema_card(question, repo, min(2400, max(budget - used - 1, 0)))
        if card:
            add(card)
    if kind != "navigation":
        # a data question gets its best types whatever they score; any other question only the strong matches
        for t in retrieve.rank_types(question, repo, k=4 if kind == "data" else 2, min_score=0.0 if kind == "data" else 4.0):
            if not add(render_type(t, min(1800, max(budget - used - 1, 0)))):
                break
            shown += 1
    if kind == "navigation":
        for i, cand in enumerate(found):
            # the top two get their cards: a location question still needs to know what the function does
            block = render_function(cand.function, min(1400, max(budget - used - 1, 0))) if i < 2 else _one_line(cand.function)
            if not add(block):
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
            if i == 0 and kind in ("behavior", "route", "cross", "data", "impact"):
                tests = retrieve.tests_for(cand.function, repo)
                if tests:
                    add("  tests that call it:\n" + "\n".join(
                        f"    {t.test_name} ({t.test_file}:{t.line}): " + (f"{t.route} " if t.route else "") + t.expectation[:160] for t in tests))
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


def render_type(t, budget_chars: int = 1800) -> str:
    head = f"{t.name}  ({t.file}:{t.start_line}-{t.end_line}, {t.kind}" + (f", extends {', '.join(t.bases)}" if t.bases else "") + ")"
    lines = [head] + [f"  {a}" for a in t.annotations]
    for f in t.fields:
        bits = [f"{f.name}" + (f": {f.type_text}" if f.type_text else "")]
        if f.default is not None:
            bits.append(f"= {f.default}")
        if f.constraints and not (len(f.constraints) == 1 and f.constraints[0] == f.default):
            bits.append("[" + ", ".join(f.constraints) + "]")
        lines.append("  " + " ".join(bits))
    if t.truncated:
        lines.append(f"  …({t.truncated} more fields not shown)")
    if t.relations:
        lines.append("  relations: " + "; ".join(t.relations))
    text = "\n".join(lines)
    return text if len(text) <= budget_chars else text[: budget_chars - 45].rsplit("\n", 1)[0] + "\n  …(card cut to fit the size budget)"


def schema_card(question: str, repo, budget_chars: int = 2400) -> str | None:
    """Database tables from the scan's schema evidence (migrations, schema files), or None when there are none."""
    from aletheore.code_graph.store import CodeGraphUnavailable, SQLiteCodeGraphStore, default_code_graph_path

    from . import retrieve

    try:
        store = SQLiteCodeGraphStore(default_code_graph_path(repo), read_only=True)
    except CodeGraphUnavailable:
        return None
    try:
        with store.snapshot():
            schema = (store.facts_sections().get("repository.database") or {}).get("schema") or {}
    except Exception:  # noqa: BLE001 - the card is an extra
        return None
    finally:
        store.close()
    tables = schema.get("tables") or []
    if not tables:
        return None
    q = set(retrieve.tokens(question))
    ranked = sorted(tables, key=lambda t: (-len(q & set(retrieve.tokens(t["name"] + " " + " ".join(c["name"] for c in t["columns"])))), t["name"]))
    lines = [f"DATABASE TABLES (from {', '.join(schema.get('sources') or [])[:160] or 'migrations'})"]
    for t in ranked:
        cols = []
        for c in t["columns"]:
            bits = [f"{c['name']} {c['type']}"]
            if c.get("primary_key"):
                bits.append("PK")
            if c.get("unique"):
                bits.append("UNIQUE")
            if c.get("nullable") is False and not c.get("primary_key"):
                bits.append("NOT NULL")
            if c.get("default") is not None:
                bits.append(f"DEFAULT {c['default']}")
            cols.append(" ".join(bits))
        lines.append(f"  {t['name']} ({t.get('file')}:{t.get('line')}): " + ", ".join(cols) + ("; checks: " + "; ".join(map(str, t["checks"])) if t.get("checks") else ""))
    for rel in (schema.get("relations") or [])[:20]:
        lines.append("  relation: " + (json.dumps(rel, separators=(",", ":")) if not isinstance(rel, str) else rel))
    text = "\n".join(lines)
    return text if len(text) <= budget_chars else text[: budget_chars - 40].rsplit("\n", 1)[0] + "\n  …(tables cut to fit the size budget)"
