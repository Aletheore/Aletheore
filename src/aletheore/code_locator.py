"""Find the files and functions a short text query most plausibly refers to.

The query is split into identifiers; the repository's source files that contain them are found (git grep when the
checkout is a git repository), and files are ranked by how many specific (rare) identifiers they hold. The result
names the functions whose bodies contain the matches, with their source, so one call can replace a grep followed by
one or more file reads. Deterministic, local and read-only; when nothing is confident it says so.
"""

from __future__ import annotations

import math
import re
import subprocess
import time
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path

from aletheore.git_exec import git_executable, git_grep_commands

TOP_K = 3
MAX_IDENTIFIERS = 25
MIN_SCORE = 4.0  # below this the best file is not worth mentioning
SINGLE_STRONG_SCORE = 12.0  # a lone matched identifier must be this specific (rare) to be trusted
PATH_MENTION_BONUS = 10.0
PATH_NAME_BONUS = 2.0
DEFAULT_DEADLINE_S = 3.0
_FILE_SCAN_CHARS = 64 * 1024
_IDENTIFIER_OVERLAP_CHARS = 4096
_EXCERPT_LINE_CHARS = 4000

_STOP = set(
    """python import print none true false return self class def function error errors test tests issue expected actual
    behavior behaviour steps reproduce example output version environment description bug fix repository library
    following source files change hidden should would could value values name names string strings object objects
    default option options command commands usage using used when with from that this have been http https github com www""".split()
)
_TEST_PATH = re.compile(
    r"(^|/)(tests?|testing|__tests__|spec)/|_test\.|\.test\.|\.spec\.|(^|/)test_[^/]*$|/testdata/|conftest"
    # PascalCase test files and test projects: FooTests.cs, FooTest.java, UnitTests/, Foo.Tests/
    r"|[A-Za-z0-9]Tests?\.(?:cs|java|kt|kts|php|scala|swift)$|(^|/)[\w.\-]*Tests?/"
)
_DUNDER = re.compile(r"^__\w+__$")
_LEADING_DOTS = re.compile(r"^(?:\.*/)+")  # `./`, `../` and `/`, but not the dot of `.github/`
_PATH_TOKEN = re.compile(r"[\w./-]+\.(?:py|go|js|mjs|cjs|ts|tsx|jsx|java|rb|rs|php|cs|kt|swift|c|cc|cpp|h)\b")



@dataclass
class Symbol:
    kind: str  # "class" | "function"
    name: str
    start: int
    end: int


@dataclass
class Candidate:
    path: str
    score: float = 0.0
    matched: list[str] = field(default_factory=list)
    path_hit: bool = False
    symbols: list[Symbol] = field(default_factory=list)



# --- extracting identifiers -----------------------------------------------------

def extract_identifiers(query: str, *, all_words: bool = False) -> tuple[dict[str, int], list[str]]:
    """Identifiers in the query with a weight each (backticked: 2 per use, otherwise 1), and any file paths it names.
    Plain English words are ignored unless `all_words` is set, for short queries an agent wrote on purpose."""
    ids: dict[str, int] = {}
    for span in re.findall(r"`([^`\n]{2,120})`", query):
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", span):
            if tok.lower() not in _STOP:
                ids[tok] = ids.get(tok, 0) + 2
    # Real audit finding (Flash Review): this pass ran over the whole query, including backticked spans - a
    # backticked identifier that also looked "codey" (underscore/camelCase/Error suffix) matched again here on
    # top of the weight-2 it already earned above, for an effective weight of 3, not the documented 2. Blanking
    # backtick spans first keeps a backticked identifier's weight at exactly what the docstring promises.
    # No {2,120} length cap here, unlike the weight-2 extraction above:
    # that cap is a sane limit on how large a span earns weight 2, but
    # blanking exists only to keep ANY backtick span out of the plain-word
    # pass below - a span over 120 chars (a pasted code block, say) didn't
    # match the weight-2 regex above either, so without a length-independent
    # blank it still reached the plain-word pass and could pick up weight 1
    # there, the same "backticked content isn't really plain text" leak
    # this whole change exists to close, Flash Review's real finding (its
    # "effective weight 3" framing describes the short-span case; a long
    # span's leak is weight 0->1, not 2->3, but it's the same defect).
    plain_query = re.sub(r"`[^`\n]*`", " ", query)
    shortest = 2 if all_words else 3  # an agent's own query may name a three-letter function
    for tok in re.findall(rf"\b[A-Za-z_][A-Za-z0-9_]{{{shortest},}}\b", plain_query):
        codey = all_words or "_" in tok or re.search(r"[a-z][A-Z]", tok) or tok.endswith("Error")
        if codey and tok.lower() not in _STOP:
            ids[tok] = ids.get(tok, 0) + 1
    return ids, _PATH_TOKEN.findall(query)


# --- locating -------------------------------------------------------------------

def _symbols_of(module: dict) -> list[Symbol]:
    syms = module.get("symbols") or {}
    out = [Symbol("class", c["name"], c["start_line"], c["end_line"]) for c in syms.get("classes") or []]
    out += [Symbol("function", f["name"], f["start_line"], f["end_line"]) for f in syms.get("functions") or []]
    return sorted(out, key=lambda s: (s.start, -s.end))


def _git_files_containing(repo: Path, ident: str, candidates: set[str], timeout: float) -> list[str] | None:
    found: list[str] = []
    for command in git_grep_commands(git_executable(), ["-l", "-z", "-w", "-F"], ident):
        r = subprocess.run(  # nosec B603 - argv[0] is git_executable()'s absolute path, args are fixed
            command, cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
        if r.returncode not in (0, 1):
            return None
        found.extend(f for f in r.stdout.split("\0") if f in candidates)
    return list(dict.fromkeys(found))


def _iter_identifier_hits(path: Path, identifiers: list[str], *, unique: bool = False, deadline: float | None = None):
    """Yield (line, identifier) hits using bounded, overlapping text windows."""
    patterns = [(identifier, re.compile(rf"\b{re.escape(identifier)}\b")) for identifier in identifiers]
    found: set[str] = set()
    overlap = min(_IDENTIFIER_OVERLAP_CHARS, max((len(item) + 2 for item in identifiers), default=2))
    tail = ""
    # The tail carries one character from before the next window's first
    # candidate, so \b at that position still sees what precedes it.
    start = 0
    line_base = 1
    with path.open("r", encoding="utf-8", errors="replace", newline=None) as source:
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                return
            chunk = source.read(_FILE_SCAN_CHARS)
            window = tail + chunk
            at_eof = not chunk
            safe_end = len(window) if at_eof else max(start, len(window) - overlap)
            for identifier, pattern in patterns:
                if unique and identifier in found:
                    continue
                for match in pattern.finditer(window, start):
                    if match.start() >= safe_end:
                        break
                    if "\n" not in match.group(0):
                        yield line_base + window.count("\n", 0, match.start()), identifier
                        if unique:
                            found.add(identifier)
                            break
            if unique and len(found) == len(patterns):
                return
            if at_eof:
                break
            context_start = safe_end - 1 if safe_end > 0 else 0
            line_base += window.count("\n", 0, context_start)
            tail = window[context_start:]
            start = safe_end - context_start


def _excerpt_lines(path: Path, wanted: set[int]) -> dict[int, str]:
    """Read only wanted line prefixes; a single minified line stays bounded."""
    selected: dict[int, str] = {}
    if not wanted:
        return selected
    last_wanted = max(wanted)
    line_number = 1
    prefix = ""
    pending = False
    with path.open("r", encoding="utf-8", errors="replace", newline=None) as source:
        while chunk := source.read(_FILE_SCAN_CHARS):
            start = 0
            while True:
                newline = chunk.find("\n", start)
                end = len(chunk) if newline < 0 else newline
                if line_number in wanted:
                    prefix += chunk[start:end][: max(0, _EXCERPT_LINE_CHARS - len(prefix))]
                pending = pending or end > start
                if newline < 0:
                    break
                if line_number in wanted:
                    selected[line_number] = prefix
                line_number += 1
                if line_number > last_wanted:
                    return selected
                prefix = ""
                pending = False
                start = newline + 1
        if line_number in wanted and pending:
            selected[line_number] = prefix
    return selected


def locate(
    prompt: str,
    repo_path: Path,
    modules: list[dict],
    *,
    top_k: int = TOP_K,
    deadline_s: float = DEFAULT_DEADLINE_S,
    min_score: float = MIN_SCORE,
    strict: bool = True,
    all_words: bool = False,
    require_confidence: bool = True,
) -> list[Candidate]:
    """Rank the repository's non-test source files for `prompt`; [] when nothing is confident or time runs out.
    `strict` drops dunder names (`__name__`, `__main__`), which say nothing about where a bug lives.
    `require_confidence=False` returns the best matches even when they are weak (an agent chose the query itself)."""
    started = time.monotonic()
    repo = Path(repo_path)
    by_path = {m["path"]: m for m in modules if m.get("path") and not _TEST_PATH.search(m["path"])}
    if not by_path:
        return []
    ids, mentioned = extract_identifiers(prompt, all_words=all_words)
    if strict:
        ids = {k: v for k, v in ids.items() if not _DUNDER.match(k)}
    if not ids and not mentioned:
        return []
    ordered = sorted(ids.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_IDENTIFIERS]
    n = len(by_path)
    candidate_set = set(by_path)
    use_git = (repo / ".git").exists()
    scores = {rel: Candidate(rel) for rel in by_path}
    nongit_hits: dict[str, list[str]] | None = None
    if not use_git and ordered:
        # Scan each source once for the whole query. Searching once per
        # identifier caused O(identifiers × files) opens and rereads on
        # exported archives and non-git directories. Retain only one hit per
        # identifier/file; ranking needs file presence, not every occurrence.
        nongit_hits = {ident: [] for ident, _weight in ordered}
        identifiers = [ident for ident, _weight in ordered]
        for rel in by_path:
            if time.monotonic() - started >= deadline_s:
                break
            present: set[str] = set()
            try:
                for _line, ident in _iter_identifier_hits(
                    repo / rel, identifiers, unique=True, deadline=started + deadline_s
                ):
                    present.add(ident)
            except OSError:
                continue
            for ident in present:
                nongit_hits[ident].append(rel)
    for ident, weight in ordered:
        # Real audit finding (Flash Review), two parts: (1) hitting the
        # deadline mid-loop used to discard every score already accumulated
        # from earlier identifiers via `return []` - a large repo whose
        # first few git grep calls are slow could get "no match" despite a
        # confident top candidate already computed. `break` instead keeps
        # whatever was found and lets the ranking/confidence check below
        # decide. (2) `_git_files_containing`'s own subprocess timeout used
        # to be a fixed 10s regardless of how much of deadline_s was left,
        # so one slow call could blow past the promised deadline by more
        # than 3x before control returned - its timeout is now derived from
        # the real remaining budget.
        remaining = deadline_s - (time.monotonic() - started)
        if use_git and remaining <= 0:
            break
        try:
            if use_git:
                hits = _git_files_containing(repo, ident, candidate_set, timeout=max(0.1, remaining))
                if hits is None:
                    continue
            else:
                hits = nongit_hits.get(ident, []) if nongit_hits is not None else []
        except (OSError, subprocess.SubprocessError):
            break
        if not hits or len(hits) > max(25, n // 6):  # absent, or too common to say anything
            continue
        idf = 1 + math.log(n / len(hits))
        for rel in hits:
            scores[rel].score += weight * idf
            scores[rel].matched.append(ident)
        low = ident.lower()
        for rel in by_path:
            if low in rel.lower():
                scores[rel].score += weight * PATH_NAME_BONUS
    for mention in mentioned:
        tail = _LEADING_DOTS.sub("", mention)
        if not tail:
            continue
        for rel in by_path:
            if rel == tail or rel.endswith("/" + tail):
                scores[rel].score += PATH_MENTION_BONUS
                scores[rel].path_hit = True

    ranked = sorted((c for c in scores.values() if c.score > 0), key=lambda c: (-c.score, c.path))
    if not ranked:
        return []
    top = ranked[0]
    confident = top.score >= min_score and (
        len(top.matched) >= 2 or top.path_hit or top.score >= SINGLE_STRONG_SCORE
    )
    if require_confidence and not confident:
        return []
    out = ranked[:top_k]
    for c in out:
        c.symbols = _symbols_of(by_path[c.path])
    return out



# --- rendering ------------------------------------------------------------------

def _innermost(line_no: int, syms: list[Symbol], kind: str) -> Symbol | None:
    inside = [s for s in syms if s.kind == kind and s.start <= line_no <= s.end]
    return min(inside, key=lambda s: s.end - s.start) if inside else None


def _select_matches(
    cands: list[Candidate],
    repo_path: Path,
    *,
    max_files: int = 3,
    max_symbols: int = 3,
    max_lines: int = 40,
    max_chars: int = 4000,
    rel_cutoff: float = 0.4,
) -> tuple[list[dict], bool]:
    """(the matches to show, best first; whether more were left out to stay under `max_chars`).
    The text report and the JSON output both use this, so they always show the same matches."""
    blocks: list[tuple[int, int, dict]] = []
    top = cands[0].score if cands else 0.0
    order = 0
    for c in [c for c in cands if c.path_hit or c.score >= rel_cutoff * top][:max_files]:
        try:
            p = Path(repo_path) / c.path
        except OSError:
            continue
        found: dict[tuple[int, int], tuple[Symbol, set[str]]] = {}
        try:
            line_hits = _iter_identifier_hits(p, c.matched)
            for line, identifier in line_hits:
                sym = _innermost(line, c.symbols, "function") or _innermost(line, c.symbols, "class")
                if sym:
                    found.setdefault((sym.start, sym.end), (sym, set()))[1].add(identifier)
        except OSError:
            continue
        # A symbol whose own name is a searched word is the definition being asked for; one that merely mentions
        # the word in its body (a caller) ranks below it, in this file and across files.
        defines = lambda sym: sym.name in c.matched  # noqa: E731
        ranked = sorted(
            found.values(),
            key=lambda t: (not defines(t[0]), -len(t[1]), t[0].end - t[0].start, t[0].start),
        )[:max_symbols]
        source_ranges: dict[tuple[int, int], tuple[int, int]] = {}
        wanted_lines: set[int] = set()
        for sym, _hit in ranked:
            end_line = sym.start if sym.kind == "class" and len(found) > 1 else sym.end
            source_ranges[(sym.start, sym.end)] = (sym.start, end_line)
            wanted_lines.update(range(sym.start, min(end_line, sym.start + max_lines - 1) + 1))
        try:
            excerpt_lines = _excerpt_lines(p, wanted_lines)
        except OSError:
            continue
        for sym, hit in sorted(ranked, key=lambda t: (not defines(t[0]), t[0].start)):
            owner = _innermost(sym.start, [s for s in c.symbols if s is not sym], "class") if sym.kind == "function" else None
            name = f"{owner.name}.{sym.name}" if owner else sym.name
            start_line, end_line = source_ranges[(sym.start, sym.end)]
            body = [excerpt_lines[line] for line in range(start_line, min(end_line, start_line + max_lines - 1) + 1)
                    if line in excerpt_lines]
            match = {
                "path": c.path,
                "name": name,
                "kind": sym.kind,
                "start_line": sym.start,
                "end_line": sym.end,
                "source": "\n".join(body[:max_lines]),
                "lines_omitted": max(0, end_line - start_line + 1 - max_lines),
            }
            blocks.append((0 if defines(sym) else 1, order, match))
            order += 1
    out: list[dict] = []
    used = 0
    for _, _, match in sorted(blocks, key=lambda t: (t[0], t[1])):
        size = len(_render_match(match))
        if used + size > max_chars and out:
            return out, True
        out.append(match)
        used += size
    return out, False


def _render_match(match: dict) -> str:
    block = f"{match['path']}::{match['name']} L{match['start_line']}-{match['end_line']}\n{match['source']}"
    if match["lines_omitted"]:
        block += f"\n... ({match['lines_omitted']} more lines; use aletheore_symbol_source for the whole function)"
    return block


def render_locate(cands: list[Candidate], repo_path: Path, **limits) -> str:
    """For each file, the functions whose code holds the matched words: a `path::Name Lstart-end` header and the raw
    source (cut at `max_lines`), best functions first. Files scoring well below the top file are left out.
    `limits` are the keyword arguments of `_select_matches`."""
    matches, truncated = _select_matches(cands, repo_path, **limits)
    out = [_render_match(m) for m in matches]
    if truncated:
        out.append("... (more matches not shown; narrow the query)")
    return "\n\n".join(out)


def _files_changed_since_scan(repo_path: Path, paths: list[str], scanned_at: object) -> list[str]:
    try:
        scan_time = datetime.fromisoformat(str(scanned_at)).timestamp()
    except ValueError:
        return []
    changed = []
    for rel in paths:
        try:
            if (Path(repo_path) / rel).stat().st_mtime > scan_time:
                changed.append(rel)
        except OSError:
            continue
    return changed


def locate_result(
    evidence: dict, repo_path: Path, query: str, *, no_match_hint: str = "try grep or a literal search"
) -> tuple[str, bool]:
    """(report text, whether anything matched). Callers that need an exit status use the flag, not the text."""
    cands = locate(query, repo_path, evidence["repository"]["modules"], all_words=True, require_confidence=False)
    text = render_locate(cands, repo_path) if cands else ""
    if not text:
        return f"no match for {query!r}; {no_match_hint}", False
    changed = _files_changed_since_scan(repo_path, [c.path for c in cands], evidence.get("scanned_at"))
    if changed:
        text = f"note: {', '.join(changed)} changed since the last scan; line ranges may be off\n\n{text}"
    return text, True


def locate_data(evidence: dict, repo_path: Path, query: str) -> dict:
    """The answer `locate_result` renders as text, as data for `aletheore locate --json`."""
    cands = locate(query, repo_path, evidence["repository"]["modules"], all_words=True, require_confidence=False)
    matches, truncated = _select_matches(cands, repo_path)
    changed = _files_changed_since_scan(repo_path, [c.path for c in cands], evidence.get("scanned_at")) if matches else []
    return {"query": query, "matches": matches, "truncated": truncated, "changed_since_scan": changed}


def locate_report(evidence: dict, repo_path: Path, query: str, *, no_match_hint: str = "try grep or a literal search") -> str:
    """What the `aletheore locate` command and the `aletheore_locate` MCP tool return for `query`."""
    return locate_result(evidence, repo_path, query, no_match_hint=no_match_hint)[0]
