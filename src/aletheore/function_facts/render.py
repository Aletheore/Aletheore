"""Plain-text cards for functions. Deterministic: the same facts always render the same bytes.

A card says what it leaves out: capped lists end with a count, and calls that could not be resolved are named."""
from __future__ import annotations

import json
import re

from .engine import parse
from .model import FunctionFacts
from .redact import redact_text
from .spec import spec_for
from .spots import Hidden


_CUT_CARD = "\n  …(card cut to fit the size budget)"
_CUT_TABLES = "\n  …(tables cut to fit the size budget)"


def _fit_budget(text: str, budget_chars: int, note: str) -> str:
    if len(text) <= budget_chars:
        return text
    if budget_chars <= 0:
        return ""
    cutoff = budget_chars - len(note)
    if cutoff <= 0:
        return text[:budget_chars]
    prefix = text[:cutoff]
    if "\n" in prefix:
        prefix = prefix.rsplit("\n", 1)[0]
    return prefix + note


def _call(c) -> str:
    args = c.args_text if len(c.args_text) <= 70 else c.args_text[:69] + "…"
    text = f"L{c.line} {c.callee_text}({args})"
    if c.when:
        text += f"  [only {c.when}]"
    if c.resolved_file and c.resolved_name:
        text += f" -> {c.resolved_file}:{c.resolved_name}"
    return text


_CLAUSE = re.compile(r"^(catch|except|rescue|when|match|case|default)\b")


def _guard_head(condition: str) -> str:
    """`if <condition>` for a branch; a catch, except, rescue, when or match clause already reads as one."""
    return condition if _CLAUSE.match(condition) else f"if {condition}"


_SHOW = {"guards": 30, "calls": 40, "returns": 10, "raises": 10, "fields": 30}


def _pick(items: list[str], cap: int, q_tokens: set[str]) -> tuple[list[str], int]:
    """At most `cap` items. When there are more, the ones that share words with the question come first (kept in source
    order), then the rest from the top; returns the items and how many were left out."""
    if len(items) <= cap:
        return items, 0
    if not q_tokens:
        return items[:cap], len(items) - cap
    from . import retrieve

    scored = sorted(range(len(items)), key=lambda i: (-len(q_tokens & set(retrieve.tokens(items[i]))), i))
    keep = sorted(scored[:cap])
    return [items[i] for i in keep], len(items) - cap


def render_function(f: FunctionFacts, budget_chars: int = 2000, question: str = "") -> str:
    from . import retrieve

    q_tokens = set(retrieve.tokens(question)) if question else set()
    omitted = dict(f.omitted)
    lines = [f"{f.qualified_name}  ({f.file}:{f.start_line}-{f.end_line})", f"  {f.signature}"]
    lines += [f"  {d}" for d in f.decorators]
    if f.docstring:
        lines.append(f"  doc: {f.docstring}")
    raw = (
        ("guards", [f"L{g.line} {_guard_head(g.condition)} -> {g.action}" for g in f.guards]),
        ("calls", [_call(c) for c in f.calls]),
        ("returns", [f"L{r.line} {r.text}" + (f" [status {r.status}]" if r.status else "") for r in f.returns]),
        ("raises", [f"L{r.line} {r.exc_type}" + (f" [status {r.status}]" if r.status else "") + (f" {r.message!r}" if r.message else "") for r in f.raises]),
        ("fields", [f"L{a.line} {a.mode} {a.target}" for a in f.fields]),
    )
    sections = []
    for kind, items in raw:
        shown, dropped = _pick(items, _SHOW[kind], q_tokens)
        if dropped:
            omitted[kind] = omitted.get(kind, 0) + dropped
        sections.append((kind, shown))
    # fit the sections into the budget by dropping the least relevant line of the longest section, so that a long list of
    # guards cannot push every call off the card (cutting the tail would do that)
    def _size() -> int:
        return sum(len(x) + 1 for x in lines) + sum(len(kind) + 6 + sum(len(i) + 5 for i in items) + (40 if omitted.get(kind) else 0) for kind, items in sections)

    from . import retrieve as _r

    def _weight(item: str) -> tuple[int, int]:
        return (len(q_tokens & set(_r.tokens(item))) if q_tokens else 0, 0)

    while _size() > budget_chars - 120:
        longest = max(sections, key=lambda s: sum(len(i) for i in s[1]) if len(s[1]) > 1 else -1)
        if len(longest[1]) <= 1:
            break
        items = longest[1]
        drop = min(range(len(items)), key=lambda i: (_weight(items[i])[0], -i))
        del items[drop]
        omitted[longest[0]] = omitted.get(longest[0], 0) + 1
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
    return _fit_budget("\n".join(lines), budget_chars, _CUT_CARD)


def _short_body(repo, fn: FunctionFacts, max_lines: int = 30, cap: int = 1500) -> str:
    """The statements of a short function, as written. The facts name what a function guards, calls and returns; the
    arithmetic and constants inside a ten-line helper (an overflow threshold, a byte limit) are in none of those."""
    if fn.end_line - fn.start_line + 1 > max_lines:
        return ""
    try:
        from pathlib import Path

        source = (Path(repo) / fn.file).read_bytes()
        spec = spec_for(fn.file)
        if spec is not None:
            source = Hidden(source, parse(fn.file, source, spec)).source
        rows = source.decode("utf-8", errors="replace").splitlines()[fn.start_line - 1 : fn.end_line]
    except OSError:
        return ""
    kept = []
    for n, row in enumerate(rows, fn.start_line):
        text = row.strip()
        if text and not text.startswith(("//", "#", "/*", "*", "--")):
            kept.append(f"    L{n} {redact_text(text)}")
    out = "  body as written:\n" + "\n".join(kept)
    return out if len(out) <= cap else out[:cap].rsplit("\n", 1)[0] + "\n    …"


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

    # room kept back for the small helpers and constants the matching functions lean on, so that a few long cards cannot use it all
    reserve = min(2000, budget // 6) if kind in ("behavior", "data", "route", "cross") else 0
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
        top = found[0].function
        hint = " ".join(c.callee_text for c in top.calls) + " " + top.signature
        for t in retrieve.rank_types(question, repo, k=4 if kind == "data" else 2, min_score=0.0 if kind == "data" else 4.0, hint=hint):
            if not add(render_type(t, min(1800, max(budget - used - 1, 0)))):
                break
            shown += 1
    if kind != "navigation" or re.search(r"\b(value|default|constant|setting|config\w*|limit|port|secret|key|code|enum)\b", question, re.I):
        picked = retrieve.rank_value_lines(question, repo)
        if picked:
            body = ["CONFIGURATION, CONSTANT AND TEMPLATE VALUES that match the question (file:line  declaration  name = value):"]
            for t, f in picked:
                shown_value = (f.default if f.default is not None else "(implicit)")
                body.append(f"  {t.file}:{f.line}  {t.name}  {f.name} = {shown_value}"[:260])
            block = "\n".join(body)
            if add(block[: max(min(2600, budget - used - 1), 0)]):
                shown += 1
    if kind == "navigation":
        for i, cand in enumerate(found):
            # the top two get their cards: a location question still needs to know what the function does
            block = render_function(cand.function, min(1400, max(budget - used - 1, 0)), question) if i < 2 else _one_line(cand.function)
            if not add(block):
                break
            shown += 1
    else:
        for i, cand in enumerate(found):
            room = min(2400 if i == 0 else 1400, max(budget - reserve - used - 1, 0))
            if room < 200 or not add(render_function(cand.function, room, question)):
                break
            shown += 1
            if i < 3:
                body = _short_body(repo, cand.function)
                if body:
                    add(body)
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
    if kind in ("behavior", "data", "route", "cross") and shown:
        # a small helper that a shown function calls (or that a helper it calls calls) often holds the actual answer: a
        # tag-to-message switch, a status mapping, the arithmetic that detects an overflow
        shown_keys = {(c.function.file, c.function.qualified_name) for c in found[:shown]}
        q_words = set(retrieve.tokens(question))
        candidates: list[tuple[int, int, int, FunctionFacts]] = []
        frontier = [c.function for c in found[:shown]]
        seen_targets: set[tuple[str, str]] = set()
        for depth in range(2):
            next_frontier = []
            for fn in frontier:
                for c in fn.calls:
                    target = by_key.get((c.resolved_file, c.resolved_name)) if c.resolved_name else None
                    key = (target.file, target.qualified_name) if target is not None else None
                    if target is None or key in shown_keys or key in seen_targets:
                        continue
                    seen_targets.add(key)
                    next_frontier.append(target)
                    if target.end_line - target.start_line > 25 or (len(target.returns) + len(target.guards) + 3 * len(target.raises) < 3 and target.end_line - target.start_line > 8):
                        continue
                    overlap = len(q_words & set(retrieve.tokens(target.qualified_name + " " + target.signature + " " + (target.docstring or ""))))
                    candidates.append((-overlap, depth, len(candidates), target))
            frontier = next_frontier
        for _, _, _, target in sorted(candidates, key=lambda x: x[:3])[:3]:
            if add("  helper called by a function above:\n" + render_function(target, min(1200, max(budget - used - 1, 0)), question)):
                body = _short_body(repo, target)
                if body:
                    add(body)
    if kind in ("behavior", "data", "route", "cross") and shown:
        # the code that turns a thrown exception into a response (a middleware case, a rescue_from, an exception handler)
        # is a different function from the one that throws, and names the exception type in a guard
        thrown = []
        for c in found[:shown]:
            for r in c.function.raises:
                name = re.split(r"[.:\\]", r.exc_type.strip())[-1] if r.exc_type else ""
                if len(name) >= 6 and name not in ("Exception", "Error", "RuntimeError", "Throwable") and name not in thrown:
                    thrown.append(name)
        shown_fns = {(c.function.file, c.function.qualified_name) for c in found[:shown]}
        handlers = 0
        for name in thrown[:6]:
            pat = re.compile(r"\b" + re.escape(name) + r"\b")
            for fn in functions:
                if handlers >= 2:
                    break
                if (fn.file, fn.qualified_name) in shown_fns or fn.end_line - fn.start_line > 120:
                    continue
                if any(pat.search(g.condition) for g in fn.guards) and not any(pat.search(r.exc_type or "") for r in fn.raises):
                    if add(f"  handles {name} thrown above:\n" + render_function(fn, min(1800, max(budget - used - 1, 0)), question + " " + name)):
                        shown_fns.add((fn.file, fn.qualified_name))
                        handlers += 1
    if kind != "navigation" and shown:
        used_consts = retrieve.constants_used_by([c.function for c in found[:min(shown, 4)]], repo)
        already = {(t.file, f.name) for t, f in (picked if "picked" in locals() and picked else [])}
        fresh = [(t, f) for t, f in used_consts if (t.file, f.name) not in already]
        if fresh:
            body = ["CONSTANTS AND ENUM MEMBERS THE FUNCTIONS ABOVE USE (file:line  declaration  name = value):"]
            body += [f"  {t.file}:{f.line}  {t.name}  {f.name} = {f.default if f.default is not None else '(implicit)'}"[:240] for t, f in fresh]
            add("\n".join(body)[: max(min(1800, budget - used - 1), 0)])
    if shown < len(found):
        lines.append(f"…({len(found) - shown} more matching functions not shown)")
    lines.append("Not checked: runtime values, dynamic dispatch, and any code the scan did not index.")
    return redact_text("\n".join(lines))  # the stored facts are clean already; route cards and bodies are read from source


def render_type(t, budget_chars: int = 1800) -> str:
    if t.kind == "value":
        head = f"{t.name}  ({t.file}:{t.start_line}-{t.end_line}, top-level value" + (f" of {t.bases[0]}" if t.bases else "") + ")"
    elif t.kind == "template":
        head = f"{t.name}  ({t.file}:{t.start_line}-{t.end_line}, JSON view template: key = expression)"
    else:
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
    return _fit_budget("\n".join(lines), budget_chars, _CUT_CARD)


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
    return _fit_budget("\n".join(lines), budget_chars, _CUT_TABLES)
