"""Format Aletheore diff results as pull request comment bodies."""

import re

from aletheore.finding_tiers import finding_tier

COMMENT_MARKER = "<!-- aletheore-diff -->"

FILE_OVERVIEW_TRUNCATION_CAP = 20
STATIC_FINDING_COMMENT_CAP = 20
STATIC_HINT_COMMENT_CAP = 100


def _secret_suffix(finding: dict) -> str:
    if finding.get("accepted"):
        return " - accepted (in .aletheore.json baseline)"
    if finding.get("likely_placeholder"):
        return " - likely placeholder"
    return ""


_MAX_UNTRUSTED_CHARS = 300
_LINE_BREAKS = re.compile(r"[\r\n\u2028\u2029\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")


def _untrusted(value: object, limit: int = _MAX_UNTRUSTED_CHARS) -> str:
    """Render repository-controlled free text as inert Markdown.

    File names, package names, tool messages and compiler diagnostics all come
    from the scanned repository, so a pull request author controls them. The
    result cannot start a link, image, HTML tag, mention, heading or list item,
    cannot close our <details> blocks, and stays on one line.
    """
    text = _LINE_BREAKS.sub(" ", str(value))
    if len(text) > limit:
        text = text[:limit] + "..."
    text = text.replace("&", "&amp;")
    for char, replacement in (
        ("\\", "\\\\"), ("`", "\\`"), ("[", "\\["), ("]", "\\]"), ("<", "&lt;"), (">", "&gt;"),
    ):
        text = text.replace(char, replacement)
    # Zero-width spaces stop GitHub resolving a mention, team ping or bare-URL autolink.
    text = text.replace("@", "@\u200b").replace("://", ":\u200b//")
    return re.sub(r"(?i)\bwww\.", "www\u200b.", text)


def _location(finding: dict) -> str:
    return f"{finding.get('path')}:{finding.get('line')}"


def _flat(value: object) -> str:
    """One line, bounded; for text that goes inside a code span."""
    return _LINE_BREAKS.sub(" ", str(value))[:_MAX_UNTRUSTED_CHARS * 2]


def _inline_code(value: object) -> str:
    return _code_span(_LINE_BREAKS.sub(" ", str(value))[:_MAX_UNTRUSTED_CHARS * 2])


def _bullets(title: str, entries: dict, formatter) -> list[str]:
    new = entries.get("new", [])
    resolved = entries.get("resolved", [])
    if not new and not resolved:
        return []

    lines = [f"**{title}**"]
    lines += [f"- 🆕 {formatter(item)}" for item in new]
    lines += [f"- ✅ resolved: {formatter(item)}" for item in resolved]
    lines.append("")
    return lines


def _static_analysis_section(diff: dict) -> list[str]:
    """Render new static findings with compact tier counts and folded hints."""
    section = diff.get("static_analysis")
    if not isinstance(section, dict):
        return []
    findings = [item for item in section.get("new", []) if isinstance(item, dict)]
    resolved = [item for item in section.get("resolved", []) if isinstance(item, dict)]
    if not findings and not resolved and not section.get("unexpected_tool_skips"):
        return []

    tiers = {tier: sum(finding_tier(item) == tier for item in findings)
             for tier in ("HIGH", "MEDIUM", "INFO")}
    confirmed = [item for item in findings if finding_tier(item) != "INFO"]
    hints = [item for item in findings if finding_tier(item) == "INFO"]
    lines = ["**Static analysis**", (
        f"New findings: HIGH {tiers['HIGH']} · MEDIUM {tiers['MEDIUM']} · INFO {tiers['INFO']}"
    )]
    if resolved:
        lines.append(f"- ✅ {len(resolved)} static-analysis finding(s) resolved")
    for finding in confirmed[:STATIC_FINDING_COMMENT_CAP]:
        location = f"{finding.get('path', '?')}:{finding.get('line', '?')}"
        rule = finding.get("rule_id", finding.get("tool", "static analysis"))
        guard = finding.get("guard")
        guard_status = guard.get("status") if isinstance(guard, dict) else None
        guard_text = f" · Guard: {guard_status}" if guard_status in {"proven", "unguarded", "unknown"} else ""
        lines.append(
            f"- **{finding_tier(finding)}** {_code_span(_flat(location))} "
            f"({_untrusted(rule, 80)}): {_untrusted(finding.get('message', ''))}{guard_text}"
        )
    if len(confirmed) > STATIC_FINDING_COMMENT_CAP:
        lines.append(f"- {len(confirmed) - STATIC_FINDING_COMMENT_CAP} additional confirmed finding(s) omitted")
    if hints:
        lines.extend(["", f"<details><summary>{len(hints)} INFO hint(s) (collapsed)</summary>", ""])
        for finding in hints[:STATIC_HINT_COMMENT_CAP]:
            location = f"{finding.get('path', '?')}:{finding.get('line', '?')}"
            rule = finding.get("rule_id", finding.get("tool", "static analysis"))
            lines.append(
                f"- {_code_span(_flat(location))} ({_untrusted(rule, 80)}): "
                f"{_untrusted(finding.get('message', ''))}"
            )
        if len(hints) > STATIC_HINT_COMMENT_CAP:
            lines.append(f"- {len(hints) - STATIC_HINT_COMMENT_CAP} additional hint(s) omitted")
        lines.extend(["", "</details>"])
    skips = section.get("unexpected_tool_skips", [])
    for skip in skips[:20]:
        lines.append(f"- ⚠️ Partial static-analysis coverage: {_untrusted(skip)}")
    if len(skips) > 20:
        lines.append(f"- {len(skips) - 20} additional coverage warning(s) omitted")
    lines.append("")
    return lines


def _symbol_change_phrase(row: dict) -> str:
    if row["status"] == "removed":
        return "removed"
    if not row["has_module_data"]:
        return ""
    if row["status"] == "added":
        added = len(row["functions_added"]) + len(row["classes_added"])
        if not added:
            return "new file"
        return f"new file, {added} symbol{'s' if added != 1 else ''}"

    parts = []
    if row["functions_added"]:
        n = len(row["functions_added"])
        parts.append(f"+{n} function{'s' if n != 1 else ''}")
    if row["functions_removed"]:
        n = len(row["functions_removed"])
        parts.append(f"-{n} function{'s' if n != 1 else ''}")
    if row["classes_added"]:
        n = len(row["classes_added"])
        parts.append(f"+{n} class{'es' if n != 1 else ''}")
    if row["classes_removed"]:
        n = len(row["classes_removed"])
        parts.append(f"-{n} class{'es' if n != 1 else ''}")
    return ", ".join(parts)


def _code_span(text: str) -> str:
    """Wrap `text` in Markdown inline-code backticks, escaping a literal
    backtick in the content by widening the fence past the longest run of
    backticks the content itself contains (GFM's own escaping rule) -
    otherwise a filename containing a backtick would prematurely close
    the code span instead of being shown as part of it.

    Padding spaces around the content are added only when the content
    itself starts or ends with a backtick - GFM's actual rule, and the
    only case where the fence would otherwise visually merge with the
    content. Real gap found by Flash Review on this PR: padding
    unconditionally (whenever any backtick appears, even mid-content)
    triggers GFM's own space-stripping rule (one leading/trailing space
    silently removed) for the common case where the padding was never
    structurally required in the first place.
    """
    if "`" not in text:
        return f"`{text}`"
    runs = re.findall(r"`+", text)
    fence = "`" * (max(len(r) for r in runs) + 1)
    if text.startswith("`") or text.endswith("`"):
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


def format_file_overview(rows: list[dict], possibly_capped: bool = False) -> str:
    """Render `history.summarize_file_changes`'s per-file rows (with a
    caller-merged "dependents_count" key - see `blast_radius_summary.
    count_direct_dependents`) as the leading section of the PR evidence-diff
    comment. Empty string when `rows` is empty (nothing GitHub reports as
    changed - `run_pr_scan_job` never calls this with an empty list in
    practice, but an empty result must never fabricate a section header
    over nothing). Otherwise always non-empty: this section is fully
    deterministic and posts on every run, regardless of tier or whether
    Flash Review ran at all.

    `possibly_capped` - True when `rows` came from a GitHub compare that
    itself hit its own file-count cap (see `github_api.
    GITHUB_COMPARE_FILES_HARD_CAP`) - past that cap, files beyond it were
    never returned at all, so "+N more" would understate the true total
    rather than merely truncate a known one; the truncation line hedges
    instead of presenting a number that reads as exact.
    """
    if not rows:
        return ""
    lines = [
        "**What changed**",
        "_Deterministic, computed from this commit's real scan and import graph - "
        "posted on every run, whether or not Flash Review found anything._",
        "",
    ]
    shown = rows[:FILE_OVERVIEW_TRUNCATION_CAP]
    for row in shown:
        parts = [_code_span(row["path"])]
        if row.get("previous_path"):
            parts.append(f"(renamed from {_code_span(row['previous_path'])})")
        phrase = _symbol_change_phrase(row)
        # The raw status word is skipped when the phrase (or the rename
        # annotation just above) already says the same thing - "removed ·
        # removed" and "renamed ... · renamed" are redundant on every PR
        # that deletes or renames a file. A status whose phrase came back
        # empty (e.g. an added non-code file, which has no module data to
        # phrase at all) keeps the raw word - it's the only signal left.
        status_redundant = (
            (row["status"] == "removed" and phrase == "removed")
            or (row["status"] == "added" and phrase.startswith("new file"))
            or (row["status"] == "renamed" and row.get("previous_path"))
        )
        if not status_redundant:
            parts.append(row["status"])
        if row["additions"] or row["deletions"]:
            parts.append(f"+{row['additions']}/-{row['deletions']}")
        if phrase:
            parts.append(phrase)
        dependents = row.get("dependents_count", 0)
        if dependents:
            parts.append(f"{dependents} other dependent{'s' if dependents != 1 else ''}")
        lines.append("- " + " · ".join(parts))
    if len(rows) > FILE_OVERVIEW_TRUNCATION_CAP:
        overflow = len(rows) - FILE_OVERVIEW_TRUNCATION_CAP
        hedge = "or more" if possibly_capped else "more"
        lines.append(f"- +{overflow} {hedge} changed file(s)")
    lines.append("")
    return "\n".join(lines)


def format_diff_comment(diff: dict, file_overview: str = "", change_diagram: str = "") -> str:
    """Return the markdown body for an ``aletheore.history.compute_diff`` result.

    `file_overview` is Piece B's per-file "what changed" section (see
    `format_file_overview`) - prepended, when non-empty, right after the
    header and before everything else, per the PR-comment-presentation
    design's "Decided" note: one leading section on this same comment,
    not a new comment type.

    `change_diagram` (see `scan_worker.blast_radius_summary.
    build_change_diagram`) is a fenced ```mermaid block GitHub renders
    natively - prepended, when non-empty, before `file_overview`: the
    diagram gives the shape of what changed, the file overview right
    below it gives the exact detail.
    """

    body = [COMMENT_MARKER, "### 🔍 Aletheore evidence diff", ""]

    if change_diagram:
        body.append(change_diagram)

    if file_overview:
        body.append(file_overview)

    for caveat in diff.get("caveats", []):
        body.append(f"> ⚠️ {caveat}")
    if diff.get("caveats"):
        body.append("")

    # Snapshot taken here, not a hardcoded "3" - the file-overview section
    # above (and caveats, just above this line) are real content that
    # existed before Piece B too, and must not count toward "nothing new
    # to report" below. A magic-number length check would silently stop
    # firing the "No new secrets..." fallback on every PR once the file
    # overview became unconditional.
    pre_findings_len = len(body)

    body += _bullets(
        "Secrets",
        diff.get("secrets", {}),
        lambda f: f"{_code_span(_flat(_location(f)))} ({_untrusted(f.get('pattern'), 80)})"
        + _secret_suffix(f),
    )
    body += _bullets(
        "Secrets in git history",
        diff.get("history_secrets", {}),
        lambda f: f"{_code_span(_flat(f.get('path')))} in {_untrusted(str(f.get('commit'))[:8], 12)} "
        f"({_untrusted(f.get('pattern'), 80)})" + _secret_suffix(f),
    )
    body += _bullets(
        "Dependency vulnerabilities",
        diff.get("vulnerabilities", {}),
        lambda f: (
            f"{_untrusted(f.get('package'), 120)} {_untrusted(f.get('installed_version'), 60)} - "
            f"{_untrusted(f.get('advisory_id'), 60)} ({_untrusted(f.get('ecosystem'), 40)})"
        ),
    )
    body += _bullets(
        "Layer violations",
        diff.get("layer_violations", {}),
        lambda f: f"{_code_span(_flat(f.get('from')))} -> {_code_span(_flat(f.get('to')))}: "
        f"{_untrusted(f.get('reason'))}",
    )
    body += _static_analysis_section(diff)
    body += _bullets(
        "Scan configuration changed",
        {"new": [w for w in (diff.get("config_changes") or {}).get("new", []) if isinstance(w, str)][:20]},
        lambda warning: _untrusted(warning),
    )

    route_impact = diff.get("removed_route_callers")
    if isinstance(route_impact, dict):
        body.append("**Removed API route callers**")
        if not route_impact.get("checked"):
            body.append("- Caller matching could not run.")
        else:
            findings = route_impact.get("findings", [])
            if findings:
                for finding in findings[:100]:
                    route = f"{finding.get('endpoint_method')} {finding.get('endpoint_path')}"
                    caller = f"{finding.get('client_method')} {finding.get('client_path')}"
                    scope = "cross-service client" if finding.get("cross_service") else "same-service client"
                    location = f"{finding.get('file')}:{finding.get('line')}"
                    body.append(
                        f"- Removed route contract {_inline_code(route)} may have a {scope} reference in "
                        f"{_inline_code(finding.get('client_service'))} at "
                        f"{_inline_code(location)} "
                        f"({_inline_code(caller)})."
                    )
                if len(findings) > 100:
                    body.append(f"- {len(findings) - 100} additional caller(s) omitted from this comment.")
            else:
                body.append("- No exact literal callers in another detected service were found.")
        for reason in route_impact.get("tools_skipped", []):
            body.append(f"- Caller matching was partial: {_untrusted(reason)}")
        body.append("")

    deltas = diff.get("aggregate_deltas", {})
    if any(deltas.get(k, 0) for k in ("module_count", "dependency_graph_edge_count", "total_commits")):
        body.append("**Aggregate deltas**")
        body.append(f"- Modules: {deltas.get('module_count', 0):+d}")
        body.append(f"- Dependency graph edges: {deltas.get('dependency_graph_edge_count', 0):+d}")
        body.append(f"- Commits: {deltas.get('total_commits', 0)}")
        body.append("")

    if len(body) <= pre_findings_len:
        body.append("No new secrets, vulnerabilities, or layer violations. ✅")

    return "\n".join(body)
