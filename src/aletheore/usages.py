"""`aletheore usages <symbol>`: every call site and reference to a function or class, across the whole repo, as one
complete, deduplicated answer that includes the matching line of source for each hit and a footer that says how far
it can be trusted.

An agent that is handed only file:line pointers still has to open each file to see what the hit actually says. This
answers the whole question - where the symbol is defined, where else it is used, and what each usage line reads -
in one call, so it does not need to be re-derived with grep plus a read per hit.
"""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from aletheore.call_edges.store import carried_note, language_for
from aletheore.fuzzy import close_matches
from aletheore.git_exec import git_executable, git_grep_commands
from aletheore.scope_filter import normalize_under
from aletheore.usage_edges import definition_state, qualified_parts, resolved_callers

USAGES_MAX_HITS = 200
_GIT_GREP_TIMEOUT_S = 15.0
_MAX_FILE_BYTES = 1_000_000


class UsagesError(Exception):
    """The request cannot be answered (unknown symbol, or the repo cannot be searched); the message is what the
    user should see."""


def _matches(path: str, pattern: str) -> bool:
    """`pattern` is a whole directory name or file name ("tests", "locale"), not a substring: "locale" must not drop
    a module called django/middleware/locale.py."""
    return pattern in path.split("/")


def _symbol_definitions(evidence: dict, symbol: str) -> list[tuple[str, str, int, int]]:
    """(path, kind, start_line, end_line) for every class/function in evidence named exactly `symbol`."""
    out: list[tuple[str, str, int, int]] = []
    for module in evidence["repository"]["modules"]:
        path = module.get("path")
        if not path:
            continue
        syms = module.get("symbols") or {}
        for kind, key in (("class", "classes"), ("function", "functions")):
            for s in syms.get(key) or []:
                if s.get("name") == symbol:
                    out.append((path, kind, s.get("start_line") or 0, s.get("end_line") or 0))
    return sorted(out, key=lambda t: (t[0], t[2]))


def _known_symbol_names(evidence: dict) -> set[str]:
    names: set[str] = set()
    for module in evidence["repository"]["modules"]:
        syms = module.get("symbols") or {}
        for key in ("classes", "functions"):
            for s in syms.get(key) or []:
                if s.get("name"):
                    names.add(s["name"])
    return names


_GIT_GREP_Z_LINE = re.compile(r"(\d+)[:\0](.*)", re.DOTALL)


def _git_grep_usages(repo_path: Path, symbol: str) -> list[tuple[str, int, str]] | None:
    """(path, line, text) for every whole-word occurrence in the files git does not ignore; None if git itself could not be used.

    `-z` NUL-delimits the pathname field, so a colon inside the path itself (legal on POSIX filesystems) can no
    longer be mistaken for the field separator. git versions differ on whether the line-number/text separator
    that follows is also NUL'd or stays a colon, so both are accepted here rather than assuming one."""
    # Use absolute PATH entries only so an untrusted scanned repo cannot shadow `git` via cwd or relative PATH.
    try:
        git = git_executable(absolute_path_only=True)
    except FileNotFoundError:
        return None
    stdout = b""
    for command in git_grep_commands(git, ["-n", "-w", "-I", "-F", "-z"], symbol):
        try:
            result = subprocess.run(command, cwd=repo_path, capture_output=True, timeout=_GIT_GREP_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode not in (0, 1):
            return None
        stdout += result.stdout
    out = []
    for raw in stdout.decode("utf-8", errors="replace").split("\n"):
        if not raw:
            continue
        path, sep, rest = raw.partition("\0")
        if not sep:
            continue
        match = _GIT_GREP_Z_LINE.match(rest)
        if match:
            out.append((path, int(match.group(1)), match.group(2).rstrip("\r")))
    return list(dict.fromkeys(out))  # the second run lists tracked files again


def _plain_scan_usages(repo_path: Path, evidence: dict, symbol: str) -> list[tuple[str, int, str]]:
    """Fallback for a repo that is not (or no longer) a git checkout: scan every file evidence knows about
    directly. Slower and only covers files the last scan parsed, unlike git grep which sees the whole tree."""
    pattern = re.compile(rf"\b{re.escape(symbol)}\b")
    out: list[tuple[str, int, str]] = []
    for module in evidence["repository"]["modules"]:
        path = module.get("path")
        if not path:
            continue
        try:
            full = Path(repo_path) / path
            if full.stat().st_size > _MAX_FILE_BYTES:
                continue
            text = full.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.split("\n"), start=1):
            if pattern.search(line):
                out.append((path, lineno, line))
    return out


def parse_selector(symbol: str) -> tuple[str | None, str | None, str]:
    """(file, qualifier, name) for `name`, `Class.name`, `file:name` or `file:Class.name`.

    The file is split off at the last single ":" only, so "ns::f" stays a name and a Windows drive letter in a path
    survives. Whether the file exists in the scan, and whether the whole string is itself a known name, is decided by
    the caller, which has the evidence."""
    file = None
    rest = symbol
    if "::" not in symbol and ":" in symbol:
        left, _, right = symbol.rpartition(":")
        if left and right and "/" not in right and "\\" not in right:
            file, rest = left, right
    qualifier = None
    if "." in rest and not rest.startswith(".") and not rest.endswith("."):
        qualifier, _, rest = rest.rpartition(".")
    return file, qualifier, rest


def _resolve_selector(evidence: dict, symbol: str, known: set[str]) -> tuple[str, str | None, str | None]:
    """(name, file, qualifier) for a request; a whole string that is itself a known name is never split."""
    if symbol in known:
        return symbol, None, None
    file, qualifier, name = parse_selector(symbol)
    if file is not None:
        file = file.replace("\\", "/").removeprefix("./")
        paths = [m.get("path") for m in evidence["repository"]["modules"] if m.get("path")]
        if file not in paths:
            close = close_matches(file, sorted(paths), n=3)
            hint = f"; closest: {', '.join(close)}" if close else ""
            raise UsagesError(f"{file!r} is not a file in the scan{hint}")
    return name, file, qualifier


def _edge_qualifier(found: list, qualifier: str) -> bool:
    """Whether an edge into this definition names `qualifier` as its owner (`R.Get` for a Go receiver method, which the
    scan does not record as a class member)."""
    for x in found:
        owner = ".".join(qualified_parts(x.callee)[:-1])
        if owner == qualifier or owner.endswith("." + qualifier):
            return True
    return False


def _inside_class(evidence: dict, path: str, start: int, qualifier: str) -> bool:
    for module in evidence["repository"]["modules"]:
        if module.get("path") == path:
            return any(c.get("name") == qualifier and c["start_line"] <= start <= c["end_line"]
                       for c in (module.get("symbols") or {}).get("classes") or [])
    return False


_STATE_REASON = {
    "skipped": "no call graph in this scan",
    "unsupported": "no call-graph support for this language",
    "failed": "call-graph extraction failed for this language",
    "no-edges": "the scan found no call edges for this language",
}


def _read_line(repo_path: Path, path: str, lineno: int, cache: dict[str, list[str]]) -> str:
    """The source text of one line, for a resolved call site that the text search did not return (an aliased call,
    for instance). Empty when the file cannot be read."""
    if path not in cache:
        try:
            cache[path] = (Path(repo_path) / path).read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            cache[path] = []
    try:
        return cache[path][lineno - 1].strip()
    except IndexError:
        return ""


def _files_changed_since_scan(repo_path: Path, paths: list[str], scanned_at: object) -> list[str] | None:
    """Files whose mtime is later than the scan, so a stale answer can say so. None when the scan time is missing
    or unreadable: "nothing changed" and "could not check" must never look the same."""
    try:
        parsed = datetime.fromisoformat(str(scanned_at))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        scan_time = parsed.timestamp()
    except ValueError:
        return None
    changed = []
    for rel in paths:
        try:
            mtime = (Path(repo_path) / rel).stat().st_mtime
        except OSError:
            # Could not check - most commonly because the file was deleted after the scan. "Could not check"
            # must never look like "nothing changed", so this counts as changed too (same fix applied to the
            # identical helper in tests_for.py per a Flash Review finding there).
            changed.append(rel)
            continue
        if mtime > scan_time:
            changed.append(rel)
    return changed


def usage_hits(evidence: dict, repo_path: Path, symbol: str) -> dict:
    """Structured form of what `usages_report` prints: where `symbol` is defined and every reference outside those
    definitions. Name-based, so a same-named symbol elsewhere is reported as another definition, never merged."""
    defs = _symbol_definitions(evidence, symbol)
    if not defs:
        raise UsagesError(f"unknown symbol {symbol!r}")
    ranges: dict[str, list[tuple[int, int]]] = {}
    for path, _kind, start, end in defs:
        ranges.setdefault(path, []).append((start, end))
    repo_path = Path(repo_path)
    hits = _git_grep_usages(repo_path, symbol) if (repo_path / ".git").exists() else None
    if hits is None:
        hits = _plain_scan_usages(repo_path, evidence, symbol)
    callers = [
        {"path": path, "line": line, "text": text.strip()[:200]}
        for path, line, text in hits
        if not any(start <= line <= end for start, end in ranges.get(path, []))
    ]
    callers.sort(key=lambda c: (c["path"], c["line"]))
    return {"definitions": [{"path": p, "line": start} for p, _k, start, _e in defs], "callers": callers}


def usages_data(
    evidence: dict,
    repo_path: Path,
    symbol: str,
    exclude: list[str] | None = None,
    under: list[str] | None = None,
) -> dict:
    """Structured answer for `usages`: the definitions, the hits, the counts the footer states, and the coverage facts.

    usages_report() renders this dict and `--json` prints it, so the two cannot disagree about a fact.
    """
    known = _known_symbol_names(evidence)
    requested = symbol
    symbol, want_file, want_class = _resolve_selector(evidence, requested, known)
    if symbol not in known:
        close = close_matches(symbol, sorted(known), n=3)
        hint = f"; closest: {', '.join(close)}" if close else ""
        raise UsagesError(f"{requested!r} is not a known function or class name in the scan{hint}")

    all_defs = _symbol_definitions(evidence, symbol)
    from aletheore.code_graph.source import call_edges_for, ref_edges_for

    call_graph, index_edges, edge_source = call_edges_for(evidence, repo_path, [d[0] for d in all_defs])
    states = {(p, st): definition_state(call_graph, p) for p, _k, st, _e in all_defs}
    sites = resolved_callers(call_graph, all_defs, name=symbol, edges=index_edges) if "ok" in states.values() else {}
    # References from the index: the places that name a definition without calling it (a subclass, an annotation, a
    # function handed on as a value). Same attribution rules as calls; each site keeps its kind.
    ref_edges = ref_edges_for(evidence, repo_path, [d[0] for d in all_defs]) if edge_source == "index" else None
    ref_sites = resolved_callers({}, all_defs, name=symbol, edges=ref_edges) if ref_edges else {}
    ref_kind: dict[tuple, set[str]] = {}
    for e in ref_edges or ():
        ref_kind.setdefault((e["caller_file"], e["line"], e["caller"], e["callee"]), set()).add(e["kind"])
    defs = [
        d for d in all_defs
        if (want_file is None or d[0] == want_file)
        and (want_class is None or _inside_class(evidence, d[0], d[2], want_class)
             or _edge_qualifier(sites.get((d[0], d[2]), []), want_class))
    ]
    if not defs:
        where = ", ".join(f"{p}:{s}" for p, _k, s, _e in all_defs[:5])
        raise UsagesError(f"{requested!r} matches no definition; {symbol!r} is defined at {where}")
    def_ranges: dict[str, list[tuple[int, int]]] = {}
    for path, _kind, start, end in all_defs:
        def_ranges.setdefault(path, []).append((start, end))

    def _inside_own_definition(path: str, lineno: int) -> bool:
        return any(start <= lineno <= end for start, end in def_ranges.get(path, []))

    repo_path = Path(repo_path)
    hits = _git_grep_usages(repo_path, symbol) if (repo_path / ".git").exists() else None
    used_git = hits is not None
    if hits is None:
        hits = _plain_scan_usages(repo_path, evidence, symbol)

    # A hit anywhere inside the definition's own start..end range is part of the definition, not a usage of it -
    # a recursive call, a class referencing its own name in a nested method, etc. must not count twice.
    non_def_hits = [h for h in hits if not _inside_own_definition(h[0], h[1])]

    exclude = exclude or []
    under = normalize_under(under)

    filtered = [
        h for h in non_def_hits if not any(_matches(h[0], e) for e in exclude) and (not under or h[0].startswith(tuple(under)))
    ]
    filtered.sort(key=lambda h: (h[0], h[1]))
    shown = filtered[:USAGES_MAX_HITS]
    truncated = len(filtered) - len(shown)

    hit_text = {(p, ln): t.strip() for p, ln, t in hits}

    def _kept(path: str) -> bool:
        return not any(_matches(path, e) for e in exclude) and (not under or path.startswith(tuple(under)))

    groups = []
    line_cache: dict[str, list[str]] = {}
    # Lines the graph resolved to ANY definition of this name: none of them is an "unattributed" textual match,
    # whichever definition a selector narrowed the answer to.
    resolved_keys: set[tuple[str, int]] = {
        (x.path, x.line) for (p, st), found in sites.items() if states[(p, st)] == "ok" for x in found if _kept(x.path)
    }
    resolved_keys |= {(x.path, x.line) for found in ref_sites.values() for x in found if _kept(x.path)}
    resolved_left_out = 0
    for path, kind, start, _end in defs:
        state = states[(path, start)]
        found = [x for x in sites.get((path, start), []) if _kept(x.path)] if state == "ok" else []
        group_left_out = len(sites.get((path, start), [])) - len(found) if state == "ok" else 0
        resolved_left_out += group_left_out
        rows = [
            {"path": x.path, "line": x.line, "text": hit_text.get((x.path, x.line)) or _read_line(repo_path, x.path, x.line, line_cache),
             "caller": x.caller, "confidence": x.confidence}
            for x in found[:USAGES_MAX_HITS]
        ]
        called = {(x.path, x.line) for x in found}
        refs: list[dict] = []
        by_ref_line: dict[tuple[str, int], dict] = {}
        for x in ref_sites.get((path, start), []):
            if not _kept(x.path) or (x.path, x.line) in called:
                continue
            kinds = ref_kind.get((x.path, x.line, x.caller, x.callee), set())
            row = by_ref_line.get((x.path, x.line))
            if row is None:
                row = by_ref_line[(x.path, x.line)] = {"path": x.path, "line": x.line, "kinds": set(), "caller": x.caller,
                                                       "confidence": x.confidence}
                refs.append(row)
            row["kinds"] |= kinds
            if x.confidence == "resolved":
                row["confidence"] = "resolved"
        by_kind: dict[str, int] = {}
        for r in refs:
            ks = r.pop("kinds")
            r["kind"] = ",".join(k for k in ("inherits", "type_ref", "value_ref") if k in ks)
            for k in r["kind"].split(","):
                by_kind[k] = by_kind.get(k, 0) + 1
        ref_rows = [
            {"path": r["path"], "line": r["line"], "text": hit_text.get((r["path"], r["line"])) or _read_line(repo_path, r["path"], r["line"], line_cache),
             "holder": r["caller"], "kind": r["kind"], "confidence": r["confidence"]}
            for r in refs[:USAGES_MAX_HITS]
        ]
        groups.append({
            "definition": {"path": path, "line": start, "kind": kind},
            "call_graph": state,
            **({"reason": _STATE_REASON[state]} if state != "ok" else {}),
            "resolved": rows,
            "resolved_total": len(found),
            "resolved_left_out": group_left_out,
            "resolved_truncated": len(found) - len(rows),
            # null when the index holds no references for this scan (an older index, or read from air.json)
            "references": ref_rows if ref_edges is not None else None,
            "references_total": len(refs),
            "references_by_kind": dict(sorted(by_kind.items())),
            "references_truncated": len(refs) - len(ref_rows),
        })
    rest = [h for h in filtered if (h[0], h[1]) not in resolved_keys]
    every_resolved = {
        (x.path, x.line) for (p, st), found in sites.items() if states[(p, st)] == "ok" for x in found
    } | {(x.path, x.line) for found in ref_sites.values() for x in found}
    # Hits the filter dropped that no definition's resolved list owns: the remainder's own left-out count.
    filtered_set = set(filtered)
    remainder_left_out = sum(1 for h in non_def_hits if h not in filtered_set and (h[0], h[1]) not in every_resolved)
    rest_shown = rest[:USAGES_MAX_HITS]
    remainder = {
        "hits": [{"path": path, "line": lineno, "text": text.strip()} for path, lineno, text in rest_shown],
        "total": len(rest),
        "left_out": remainder_left_out,
        "truncated": len(rest) - len(rest_shown),
        "attributed_to": ({"path": defs[0][0], "line": defs[0][2]} if len(all_defs) == 1 else None),
    }
    ok_languages = {language_for(p) for (p, _s), st in states.items() if st == "ok"}
    by_language = (call_graph.get("stats") or {}).get("by_language") or {}

    all_paths = sorted({p for p, _l, _t in filtered} | {p for p, _k, _s, _e in defs} | {p for p, _l in resolved_keys})
    return {
        "symbol": requested,
        "name": symbol,
        "definitions": [{"path": path, "line": start, "kind": kind} for path, kind, start, _end in defs],
        "usages": [{"path": path, "line": lineno, "text": text.strip()} for path, lineno, text in shown],
        "total": len(filtered),
        "left_out": len(non_def_hits) - len(filtered),
        "truncated": truncated,
        "search": "git-grep" if used_git else "evidence",
        "groups": groups,
        "remainder": remainder,
        "resolved_left_out": resolved_left_out,
        "coverage": {
            "changed_since_scan": _files_changed_since_scan(repo_path, all_paths, evidence.get("scanned_at")),
            "call_graph": {
                "used": any(states[(p, st)] == "ok" for p, _k, st, _e in defs),
                "truncated": bool(call_graph.get("truncated")),
                "source": edge_source,
                "failed_languages": list(call_graph.get("failed_languages") or []),
                "carried_from": call_graph.get("carried_from"),
                "by_language": {k: v for k, v in by_language.items() if k in ok_languages},
            },
        },
    }


def usages_report(
    evidence: dict,
    repo_path: Path,
    symbol: str,
    exclude: list[str] | None = None,
    under: list[str] | None = None,
    resolved_only: bool = False,
) -> str:
    data = usages_data(evidence, repo_path, symbol, exclude, under)
    symbol = data["symbol"]
    defs = data["definitions"]
    groups = data["groups"]
    graph_used = data["coverage"]["call_graph"]["used"]

    changed = data["coverage"]["changed_since_scan"]
    if changed is None:
        fresh = "freshness unknown (the evidence has no readable scan time), so re-scan if the code changed"
    elif not changed:
        fresh = "no listed file changed since the scan (files added after it are not covered)"
    else:
        extra = f", {', '.join(changed[:3])}{', ...' if len(changed) > 3 else ''}"
        fresh = f"STALE: {len(changed)} file(s) changed after the scan{extra}; re-scan before relying on this"

    search_method = "git grep (whole tree)" if data["search"] == "git-grep" else "evidence-scanned files only (not a git checkout)"
    rest = data["remainder"]
    def _left_out(n: int) -> str:
        return f" ({n} more left out by --exclude/--under)" if n else ""

    excl = _left_out(data["left_out"])
    graph_truncated = data["coverage"]["call_graph"]["truncated"]

    if not graph_used:
        shown = data["usages"]
        lines: list[str] = [f"Defined ({len(defs)}):", *[f"{d['path']}:{d['line']} ({d['kind']})" for d in defs]]
        reasons = sorted({g["reason"] for g in groups if g.get("reason")})
        lines.append(f"(call graph unavailable: {'; '.join(reasons)}; answered by text match)")
        lines.append("")
        trunc = f" (showing first {len(shown)})" if data["truncated"] else ""
        lines.append(f"Used {data['total']} time(s) outside its own definition{excl}{trunc}:")
        lines += [f"{u['path']}:{u['line']}: {u['text']}" for u in shown]
        if data["truncated"]:
            lines.append(f"... {data['truncated']} more not shown; narrow with --exclude/--under")
        lines.append("")
        lines.append(
            f"Coverage: literal whole-word text match via {search_method}, not semantic - this includes the same "
            "text inside comments, strings and docstrings, and any unrelated symbol that happens to share this exact "
            "name in another scope. Not tracked: dynamic dispatch (getattr, string-based plugin loading) and renamed "
            f"imports that alias the symbol under a different local name. {fresh}. This list does not need to be "
            "re-derived with grep."
        )
        return "\n".join(lines)

    lines = [f"Defined ({len(defs)}):", *[f"{d['path']}:{d['line']} ({d['kind']})" for d in defs], ""]
    for g in groups:
        d = g["definition"]
        head = f"{d['path']}:{d['line']} ({d['kind']})"
        if g["call_graph"] != "ok":
            lines.append(f"{head} - call graph unavailable ({g['reason']}); see the textual matches below")
            lines.append("")
            continue
        warn = ", graph truncated: may be incomplete" if graph_truncated else ""
        lines.append(f"{head} - Resolved calls ({g['resolved_total']}{warn}){_left_out(g['resolved_left_out'])}:")
        for x in g["resolved"]:
            lines.append(f"  {x['path']}:{x['line']}: {x['text']}   in {x['caller']}   [{x['confidence']}]")
        if g["resolved_truncated"]:
            lines.append(f"  ... {g['resolved_truncated']} more not shown; narrow with --exclude/--under")
        if g.get("references_total"):
            kinds = ", ".join(f"{n} {k}" for k, n in g["references_by_kind"].items())
            lines.append(f"{head} - References, named without a call ({g['references_total']}: {kinds}):")
            for x in g["references"]:
                lines.append(f"  {x['path']}:{x['line']}: {x['text']}   in {x['holder']}   [{x['kind']}, {x['confidence']}]")
            if g["references_truncated"]:
                lines.append(f"  ... {g['references_truncated']} more not shown; narrow with --exclude/--under")
        lines.append("")
    unanswered = sum(1 for g in groups if g["call_graph"] != "ok")
    hide_text = resolved_only and not unanswered
    if not hide_text and rest["total"]:
        single = rest["attributed_to"] is not None and not unanswered
        with_refs = any(g.get("references") is not None for g in groups)
        label = (("Textual matches not resolved to a call or reference" if with_refs else "Textual matches not resolved to a call")
                 if single else "Textual matches not attributed to any definition")
        if resolved_only:
            label += f" (shown despite --resolved-only: the call graph cannot answer for {unanswered} definition(s))"
        lines.append(f"{label} ({rest['total']}){_left_out(rest['left_out'])}:")
        lines += [f"  {h['path']}:{h['line']}: {h['text']}" for h in rest["hits"]]
        if rest["truncated"]:
            lines.append(f"  ... {rest['truncated']} more not shown; narrow with --exclude/--under")
        lines.append("")
    elif hide_text and rest["total"]:
        lines.append(f"({rest['total']} textual matches hidden by --resolved-only)")
        lines.append("")

    cg = data["coverage"]["call_graph"]
    stats = ", ".join(
        f"{lang}: {v.get('edges', 0)} resolved of {v.get('call_sites', 0)} call sites ({v.get('unresolved', 0)} unresolved)"
        for lang, v in sorted(cg["by_language"].items())
    )
    failed = f" Call-graph extraction failed for: {', '.join(cg['failed_languages'])}." if cg["failed_languages"] else ""
    lines.append(
        "Coverage: resolved calls come from the call graph built at the last scan"
        f"{' (truncated at its edge cap)' if cg['truncated'] else ''}" + (f" ({stats})" if stats else "") + f".{failed} "
        "Calls outside any function (module level), dynamic dispatch (getattr, string-based plugin loading), calls "
        "that need a receiver's type to resolve, and renamed imports may not be resolved; they appear under the "
        f"textual matches (found by {search_method}), which also include comments, strings and docstrings, "
        f"and any unrelated symbol that happens to share this exact name in another scope. {fresh[0].upper()}{fresh[1:]}."
        + (f" Note: {carried}." if (carried := carried_note(evidence)) else "")
        + (" References (a base class, a type annotation, a function or class handed on as a value) come from the same "
           "scan's code graph index and are listed apart from calls." if any(g.get("references") is not None for g in groups) else "")
    )
    return "\n".join(lines)
