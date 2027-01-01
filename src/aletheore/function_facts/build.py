"""Extract facts for every source file in a repository. One failing file or language never blocks the others."""
from __future__ import annotations

from pathlib import Path

from dataclasses import replace

from . import cpp_prep
from .datamodel import extract_types
from .embedded import EMBEDDED_SUFFIXES, MAX_NOTEBOOK_BYTES, SUFFIX_OF, Inside, embedded_source, is_embedded, on_real_lines, page_scripts
from .engine import MODULE, extract_file, parse
from .model import SCRIPT, FileFacts
from .redact import redact_facts
from .spec import _REGISTRY, LanguageSpec, spec_for
from .spots import Hidden
from .work import TooMuchWork

MAX_FILE_BYTES: int | None = None   # source files are indexed regardless of byte size
MAX_LINE_BYTES = 2_000              # a file whose average line is this long is minified


def _skip(source: bytes) -> str:
    """Why a file is not worth reading, or ""."""
    if MAX_FILE_BYTES is not None and len(source) > MAX_FILE_BYTES:
        return "too_large"
    lines = source.count(b"\n") + 1
    return "minified" if len(source) / lines > MAX_LINE_BYTES / 4 and len(source) > 20_000 else ""


def skipped_file(rel: str, reason: str) -> FileFacts:
    """A file nothing was read from. It is kept, so that no facts is never taken for nothing there."""
    spec = spec_for(rel)
    return FileFacts(rel, spec.name if spec is not None else "", (), skipped=reason)


def _without_credentials(rel: str, alias: str, source: bytes, root, spec: LanguageSpec, types: bool = True) -> FileFacts:
    """What `source` holds once the credentials told by their place are taken out of it."""
    hidden = Hidden(source, root)
    if hidden:
        source, root = hidden.source, parse(alias, hidden.source, spec)
    facts = extract_file(rel, source, spec, root)
    if types:
        facts = replace(facts, types=tuple(extract_types(rel, source, spec, root)))
    if not hidden:
        return facts
    return replace(facts, functions=tuple(replace(fn, calls=tuple(replace(c, col=hidden.column(c.line, c.col)) for c in fn.calls)) for fn in facts.functions))


def facts_in(rel: str, source: bytes, spec: LanguageSpec, ctx, how: Inside) -> FileFacts:
    """The facts of one file, on its real lines and without credentials."""
    src, root = cpp_prep.parse(how.alias, source, spec, ctx)
    facts = add_scripts(_without_credentials(rel, how.alias, src, root, spec), how)
    return on_real_lines(redact_facts(facts), how.lines)


def add_scripts(facts: FileFacts, how: Inside) -> FileFacts:
    """With the functions of the `<script>` blocks in the same file. Code in no function there belongs to `<script>`."""
    if how.scripts is None:
        return replace(facts, partial=True) if how.cut else facts
    page = _without_credentials(facts.file, "x.js", how.scripts, parse("x.js", how.scripts, spec_for("x.js")), spec_for("x.js"), types=False)
    functions = [replace(fn, qualified_name=SCRIPT) if fn.qualified_name == MODULE else fn for fn in page.functions]
    return replace(facts, functions=(*facts.functions, *functions), partial=facts.partial or page.partial)


def _scripts_in(rel: str, data: bytes) -> tuple[bytes | None, bool]:
    """(the page's JavaScript, whether it was given up on): the rest of the page is still worth reading."""
    try:
        return page_scripts(rel, data), False
    except TooMuchWork:
        return None, True


def read_sources(repo: Path) -> tuple[dict[str, bytes], dict[str, str], dict[str, Inside]]:
    """By repo-relative path: the source of each file to extract; the reason for each one left out; and, for a file that holds
    code among other things, how to read it. Its source is then that code alone."""
    from aletheore.call_edges.model import source_files

    spec_for("x.py")  # registers the language modules before the registry is read
    sources: dict[str, bytes] = {}
    skipped: dict[str, str] = {}
    inside: dict[str, Inside] = {}
    for path in source_files(repo, {*_REGISTRY, *EMBEDDED_SUFFIXES}):
        rel = path.relative_to(repo).as_posix()
        try:
            data = path.read_bytes()
        except OSError:
            skipped[rel] = "unreadable"
            continue
        book = rel.lower().endswith(".ipynb")
        reason = _skip(data) if not book else "too_large" if len(data) > MAX_NOTEBOOK_BYTES else ""
        if is_embedded(rel) and not reason:
            try:
                found = embedded_source(rel, data)
            except Exception:  # noqa: BLE001 - a broken notebook or template must not stop the scan
                skipped[rel] = "failed"
                continue
            if found is None:
                continue                           # a notebook in a language that is not read
            inside[rel] = Inside("x" + SUFFIX_OF[found[1]], found[2], *_scripts_in(rel, data))
            data = found[0]
            reason = _skip(data) if book else ""
        elif not reason and rel.lower().endswith((".php", ".phtml")) and (scripts := _scripts_in(rel, data)) != (None, False):
            inside[rel] = Inside(rel, None, *scripts)
        if reason:
            skipped[rel] = reason
        else:
            sources[rel] = data
    return sources, skipped, inside


def extract_repo(repo: Path, only: set[str] | None = None) -> list[FileFacts]:
    """Facts for each source file, in path order. `only` limits the walk to those repo-relative paths (the grammar and macro
    choices for C and C++ still look at the whole repository). Credential values are redacted, as in a scan."""
    sources, skipped, inside = read_sources(repo)
    specs, ctx, _ = cpp_prep.plan(sources)
    specs.update({rel: spec_for(i.alias) for rel, i in inside.items()})
    out: list[FileFacts] = []
    for rel, source in sources.items():
        spec = specs.get(rel)
        if spec is None or (only is not None and rel not in only):
            continue
        try:
            out.append(facts_in(rel, source, spec, ctx if rel.lower().endswith(cpp_prep.C_FAMILY) else None, inside.get(rel, Inside(rel))))
        except Exception:  # noqa: BLE001 - a file the grammar chokes on must not stop the scan
            skipped[rel] = "failed"
    out += [skipped_file(rel, reason) for rel, reason in skipped.items() if only is None or rel in only]
    return sorted(out, key=lambda f: f.file)
