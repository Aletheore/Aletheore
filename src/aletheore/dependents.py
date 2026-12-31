"""`aletheore dependents <file>`: every file that imports a file, directly or through a chain of other imports, as one
complete, deduplicated, sorted list with a footer that says how far it can be trusted.

An agent that is handed only "direct importers, once per import statement" has to loop, merge and double-check with
grep. This answers the whole question in one call and states what it covers so the answer can be used as is.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from aletheore.fuzzy import close_matches
from aletheore.scope_filter import (  # noqa: F401  (is_test_path re-exported)
    in_scope,
    is_test_path,
    ignored_test_patterns,
    normalize_under,
    plural,
    resolve_target,
    runtime_import_examples,
)


class DependentsError(Exception):
    """The request cannot be answered (unknown file); the message is what the user should see."""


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
            if (Path(repo_path) / rel).stat().st_mtime > scan_time:
                changed.append(rel)
        except OSError:
            continue
    return changed


def dependents_of(evidence: dict, target: str | set[str]) -> tuple[list[str], set[str]]:
    """(all transitive dependents, the direct ones), none of them one of the seeds. `target` is one file or a set of
    files treated as one unit (every file of a package)."""
    seeds = {target} if isinstance(target, str) else set(target)
    by_path = {m["path"]: m for m in evidence["repository"]["modules"] if m.get("path")}
    direct = {p for s_ in seeds for p in (by_path[s_].get("imported_by") or []) if p not in seeds}
    seen = set(direct)
    queue = sorted(direct)
    while queue:
        for dep in by_path.get(queue.pop(), {}).get("imported_by") or []:
            if dep not in seeds and dep not in seen:
                seen.add(dep)
                queue.append(dep)
    return sorted(seen), direct


def _dir_of(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else "."


def dependents_data(
    evidence: dict, repo_path: Path, target: str, exclude: list[str] | None = None, under: list[str] | None = None,
    no_tests: bool = False, packages: bool = False,
) -> dict:
    """Structured answer: the list a caller can consume, the counts the footer states, and the coverage facts.

    dependents_report() renders this dict and `--json` prints it, so the two cannot disagree about a fact.
    """
    modules = evidence["repository"]["modules"]
    by_path = {m["path"]: m for m in modules if m.get("path")}
    known = set(by_path) | {_dir_of(p) for p in by_path}
    target = resolve_target(target, known, repo_path)
    if target in by_path:
        seeds = {target}
        unit = "file"
    else:
        seeds = {p for p in by_path if _dir_of(p) == target}
        unit = "package"
        if not seeds:
            close = close_matches(target, list(by_path) + sorted({_dir_of(p) for p in by_path}), n=3)
            hint = f"; closest: {', '.join(close)}" if close else ""
            raise DependentsError(f"{target!r} is not a module or a directory with modules in the scan{hint}")

    allp, direct = dependents_of(evidence, seeds)
    exclude = exclude or []
    prefixes = normalize_under(under)
    shown = [p for p in allp if in_scope(p, exclude, prefixes, no_tests)]
    dropped = len(allp) - len(shown)
    dirs = sorted({_dir_of(p) for p in shown}) if packages else []
    if packages:
        # same unit as the header: packages that vanished entirely, not files
        dropped = len({_dir_of(p) for p in allp}) - len(dirs)

    language = by_path[sorted(seeds)[0]].get("language") or "unknown"
    return {
        "target": target,
        "unit": unit,
        "seeds": sorted(seeds),
        "dependents": shown if not packages else [],
        "packages": dirs,
        "count": len(dirs) if packages else len(shown),
        "direct": sorted(direct),
        "transitive_only": len(allp) - len(direct),
        "left_out": dropped,
        "coverage": {
            "language": language,
            "modules": len(modules),
            "unparseable": len(evidence["repository"].get("unparseable_files") or []),
            "changed_since_scan": _files_changed_since_scan(
                repo_path, [*sorted(seeds), *allp], evidence.get("scanned_at")
            ),
        },
        "not_covered": [] if no_tests else ignored_test_patterns(repo_path),
    }


def dependents_report(
    evidence: dict, repo_path: Path, target: str, exclude: list[str] | None = None, under: list[str] | None = None,
    no_tests: bool = False, packages: bool = False,
) -> str:
    data = dependents_data(evidence, repo_path, target, exclude, under, no_tests, packages)
    target = data["target"]
    left_out = data["left_out"]
    excl = f" ({left_out} more left out by --exclude/--under/--no-tests)" if left_out else ""
    count = data["count"]
    if packages:
        head = (
            f"{plural(count, 'package')} (director{'y' if count == 1 else 'ies'}) "
            f"{'imports' if count == 1 else 'import'} {target}, directly or through other imports{excl}:"
        )
        body = data["packages"]
    else:
        head = (
            f"{plural(count, 'file')} {'imports' if count == 1 else 'import'} {target}, "
            f"directly or through other imports{excl}:"
        )
        body = data["dependents"]

    coverage = data["coverage"]
    changed = coverage["changed_since_scan"]
    seeds = set(data["seeds"])
    unit = data["unit"]
    if changed is None:
        fresh = "freshness unknown (the evidence has no readable scan time), so re-scan if the code changed"
    elif not changed:
        fresh = "no listed file changed since the scan (files added after it are not covered)"
    else:
        extra = f", {', '.join(changed[:3])}{', ...' if len(changed) > 3 else ''}"
        who = f"the {unit} asked about and " if seeds & set(changed) else ""
        fresh = f"STALE: {who}{len(changed)} file(s) changed after the scan{extra}; re-scan before relying on this"
    what = "this file" if unit == "file" else f"this package ({len(seeds)} files)"
    footer = (
        f"Repo-wide {what} has {plural(len(data['direct']), 'direct importer')} plus {data['transitive_only']} that reach "
        f"it through other files (before --under/--exclude), deduplicated. Coverage: static {coverage['language']} "
        f"imports only, {coverage['modules']} modules indexed, {coverage['unparseable']} unparseable; {fresh}. "
        f"Not tracked: imports built at run time ({runtime_import_examples({coverage['language']})}). For static imports "
        "this list does not need to be re-derived with grep."
    )
    if data["not_covered"]:
        footer += (
            f" Not covered: tests under {', '.join(data['not_covered'])} are excluded by ignored_paths in .aletheore.json, so "
            "any test files that import this are missing from the list."
        )
    return "\n".join([head, *body, "", footer])
