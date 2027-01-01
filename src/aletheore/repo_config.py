import copy
import fnmatch
import json
import math
import re
from collections.abc import Callable
from pathlib import Path, PurePath

from aletheore.safe_io import read_text_or_none

DISABLEABLE_CHECKS = {"vulnerabilities", "licenses", "endpoints", "secrets_history", "schema", "static_analysis"}
SEVERITY_LEVELS = ("critical", "high", "medium", "low")
MAX_REPO_CONFIG_BYTES = 1024 * 1024

DEFAULT_CONFIG = {
    "layer_markers": {},
    "cluster_resolution": 1.0,
    "dead_code_entry_points": [],
    "accepted_secrets": [],
    "ignored_paths": [],
    "disabled_checks": [],
    "severity_threshold": None,
    "exact_edges": {"index": [], "mode": "all"},
}


def _as_finite_float(value: object) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        converted = float(value)
    except OverflowError:
        return None
    return converted if math.isfinite(converted) else None


def load_repo_config(repo_path: Path) -> dict:
    """Reads .aletheore.json if present, returns DEFAULT_CONFIG merged with
    whatever valid keys/types it contains. Never raises - malformed JSON, a
    missing file, or a wrong-typed value for a key all fall back to that
    key's default rather than surfacing an error mid-scan.
    """
    result = copy.deepcopy(DEFAULT_CONFIG)
    config_file = repo_path / ".aletheore.json"
    if not config_file.exists():
        return result

    text = read_text_or_none(config_file, encoding="utf-8", errors="ignore", max_bytes=MAX_REPO_CONFIG_BYTES)
    if text is None:
        return result
    return parse_repo_config(text)


def parse_repo_config(raw_text: str | None) -> dict:
    """Same parsing/validation as load_repo_config, for a caller that
    already has the config file's text some other way than a local
    filesystem path - e.g. fetched from GitHub's Contents API for a repo
    that was never cloned (see scan_worker.jobs._run_flash_review, which
    reviews a PR diff purely via the GitHub API with no local checkout to
    read a Path from). raw_text is None for "no .aletheore.json at this
    ref" (GitHub's Contents API 404), same as load_repo_config's missing-
    file case.
    """
    result = copy.deepcopy(DEFAULT_CONFIG)
    if raw_text is None:
        return result

    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, RecursionError):
        return result
    if not isinstance(data, dict):
        return result

    layer_markers = data.get("layer_markers", {})
    if isinstance(layer_markers, dict):
        # Real bug found via audit: an unvalidated rank flows straight into
        # architecture.detect_layer_violations's `from_rank < to_rank`
        # comparison. A string rank (e.g. from a user who quoted their
        # numbers) silently compares lexicographically instead of
        # numerically ("2" < "10" is False), producing false negatives -
        # a real inner-to-outer violation goes unreported with no error.
        # Mixing a string-ranked custom marker with any of this module's
        # own built-in int-ranked markers raises TypeError mid-comparison,
        # crashing the whole `aletheore scan`, not just layer-violation
        # detection. cluster_resolution two lines below is already
        # type-checked for exactly this reason; this closes the same gap
        # for layer_markers.
        result["layer_markers"] = {
            name: rank
            for name, rank in layer_markers.items()
            if isinstance(name, str) and isinstance(rank, int) and not isinstance(rank, bool)
        }

    resolved_cluster = _as_finite_float(data.get("cluster_resolution", 1.0))
    if resolved_cluster is not None and resolved_cluster > 0:
        result["cluster_resolution"] = resolved_cluster

    dead_code_entry_points = data.get("dead_code_entry_points", [])
    if isinstance(dead_code_entry_points, list):
        result["dead_code_entry_points"] = [p for p in dead_code_entry_points if isinstance(p, str)]

    accepted_secrets = data.get("accepted_secrets", [])
    if isinstance(accepted_secrets, list):
        result["accepted_secrets"] = [e for e in accepted_secrets if isinstance(e, dict)]

    ignored_paths = data.get("ignored_paths", [])
    if isinstance(ignored_paths, list):
        result["ignored_paths"] = [p for p in ignored_paths if isinstance(p, str)]

    result["exact_edges"] = {"index": [], "mode": "all"}
    exact = data.get("exact_edges")
    if isinstance(exact, dict):
        if isinstance(exact.get("index"), list):
            result["exact_edges"]["index"] = [p for p in exact["index"] if isinstance(p, str)]
        if exact.get("mode") in ("safe", "all", "off"):
            result["exact_edges"]["mode"] = exact["mode"]

    disabled_checks = data.get("disabled_checks", [])
    if isinstance(disabled_checks, list):
        result["disabled_checks"] = [c for c in disabled_checks if isinstance(c, str) and c in DISABLEABLE_CHECKS]

    severity_threshold = data.get("severity_threshold")
    if isinstance(severity_threshold, str) and severity_threshold in SEVERITY_LEVELS:
        result["severity_threshold"] = severity_threshold

    return result


def validate_repo_config_text(raw_text: str | None) -> list[str]:
    """Human-readable problems with a .aletheore.json's text. Empty when the
    text is None (no file) or fully valid. parse_repo_config still applies the
    defaults for whatever is wrong; this only reports it, so a typo is visible
    instead of being silently ignored."""
    if raw_text is None:
        return []
    try:
        data = json.loads(raw_text)
    except RecursionError:
        return [".aletheore.json is nested too deeply to parse; every setting falls back to its default"]
    except json.JSONDecodeError as exc:
        return [
            f".aletheore.json is not valid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno}); "
            "every setting falls back to its default"
        ]
    if not isinstance(data, dict):
        return [
            f".aletheore.json must be a JSON object, not {type(data).__name__}; "
            "every setting falls back to its default"
        ]
    problems: list[str] = []
    for key in data:
        if key == "$schema":
            if not isinstance(data[key], str):
                problems.append(".aletheore.json: $schema must be a string; ignored")
            continue
        if key not in DEFAULT_CONFIG:
            problems.append(
                f".aletheore.json: unknown key {key!r} ignored (known keys: {', '.join(sorted(DEFAULT_CONFIG))})"
            )

    def is_number(value: object) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    if "layer_markers" in data:
        markers = data["layer_markers"]
        if not isinstance(markers, dict):
            problems.append(".aletheore.json: layer_markers must be an object of name to integer rank; ignored")
        else:
            for name, rank in markers.items():
                if not isinstance(name, str):
                    problems.append(f".aletheore.json: layer_markers key {name!r} must be a string; entry ignored")
                elif not (isinstance(rank, int) and not isinstance(rank, bool)):
                    problems.append(f".aletheore.json: layer_markers[{name!r}] must be an integer rank; entry ignored")
    if "cluster_resolution" in data:
        value = data["cluster_resolution"]
        if not is_number(value):
            problems.append(f".aletheore.json: cluster_resolution must be a number, got {value!r}; using 1.0")
        else:
            finite_value = _as_finite_float(value)
            if finite_value is None:
                problems.append(f".aletheore.json: cluster_resolution must be a finite number, got {value!r}; using 1.0")
            elif finite_value <= 0:
                problems.append(f".aletheore.json: cluster_resolution must be greater than 0, got {value!r}")
    for key, item_type in (("dead_code_entry_points", str), ("ignored_paths", str), ("accepted_secrets", dict)):
        if key not in data:
            continue
        value = data[key]
        if not isinstance(value, list):
            problems.append(f".aletheore.json: {key} must be a list; ignored")
        else:
            bad = sum(1 for entry in value if not isinstance(entry, item_type))
            if bad:
                problems.append(
                    f".aletheore.json: {key} has {bad} entr{'y' if bad == 1 else 'ies'} that "
                    f"{'is' if bad == 1 else 'are'} not {'a string' if item_type is str else 'an object'}; ignored"
                )
    if "exact_edges" in data:
        value = data["exact_edges"]
        if not isinstance(value, dict) or not isinstance(value.get("index", []), list):
            problems.append(".aletheore.json: exact_edges must be an object with an index list; ignored")
        else:
            bad_index = sum(1 for entry in value.get("index", []) if not isinstance(entry, str))
            if bad_index:
                problems.append(
                    f".aletheore.json: exact_edges.index has {bad_index} "
                    f"entr{'y' if bad_index == 1 else 'ies'} that "
                    f"{'is' if bad_index == 1 else 'are'} not a string; ignored"
                )
            if value.get("mode", "all") not in ("safe", "all", "off"):
                problems.append(f".aletheore.json: exact_edges.mode must be \"all\", \"safe\" or \"off\", got {value['mode']!r}; using \"all\"")
    if "disabled_checks" in data:
        value = data["disabled_checks"]
        if not isinstance(value, list):
            problems.append(".aletheore.json: disabled_checks must be a list; ignored")
        else:
            for check in value:
                if not isinstance(check, str) or check not in DISABLEABLE_CHECKS:
                    problems.append(
                        f".aletheore.json: disabled_checks has unknown value {check!r} ignored "
                        f"(valid: {', '.join(sorted(DISABLEABLE_CHECKS))})"
                    )
    if "severity_threshold" in data:
        value = data["severity_threshold"]
        if value is not None and not (isinstance(value, str) and value in SEVERITY_LEVELS):
            problems.append(
                f".aletheore.json: severity_threshold must be one of {', '.join(SEVERITY_LEVELS)} or null, "
                f"got {value!r}; no threshold applied"
            )
    return problems


def config_scip_paths(repo_path: Path) -> tuple[list[Path], list[str]]:
    """(index files named by exact_edges.index that lie inside the repository, a problem line for each that does not).
    A checked-in config must not be able to point the scanner at a file elsewhere on the machine, and the hosted
    worker reads the same config."""
    try:
        root = repo_path.resolve()
    except (OSError, RuntimeError, ValueError):
        return [], [".aletheore.json: repository root could not be resolved for exact_edges.index"]
    inside: list[Path] = []
    problems: list[str] = []
    for entry in load_repo_config(repo_path)["exact_edges"]["index"]:
        if "\x00" in entry:
            problems.append(f".aletheore.json: exact_edges.index entry {entry!r} contains a NUL byte; ignored")
            continue
        try:
            full = (root / entry).resolve()
        except (OSError, RuntimeError, ValueError):
            problems.append(f".aletheore.json: exact_edges.index entry {entry!r} could not be resolved; ignored")
            continue
        if full == root:
            problems.append(f".aletheore.json: exact_edges.index entry {entry!r} resolves to the repository root; ignored")
        elif root in full.parents:
            inside.append(full)
        else:
            problems.append(f".aletheore.json: exact_edges.index entry {entry!r} is outside the repository; ignored")
    return inside, problems


def load_repo_config_warnings(repo_path: Path) -> list[str]:
    """validate_repo_config_text for the repository's own .aletheore.json."""
    config_file = repo_path / ".aletheore.json"
    if not config_file.exists():
        return []
    try:
        text = config_file.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return [f".aletheore.json could not be read ({exc.strerror or exc.__class__.__name__}); every setting falls back to its default"]
    return validate_repo_config_text(text) + config_scip_paths(repo_path)[1]


def _segments_match(pattern_segments: list[str], candidate_segments: list[str]) -> bool:
    """True if pattern_segments matches a PREFIX of candidate_segments - so a
    directory-shaped pattern excludes everything beneath it (the pattern is
    allowed to run out before the candidate does; the reverse isn't a
    match). "**" is the one construct allowed to cross a "/" boundary
    (matches zero or more whole segments); a plain "*"/"?" stays scoped to
    one segment via fnmatch, matching real gitignore semantics rather than
    fnmatch's own no-path-awareness "*" (which matches straight through
    "/" - confirmed directly: the old whole-string fnmatch call made
    "docs/*" match "docs/sub/x.md" too, when gitignore's "*" doesn't cross
    directory boundaries).

    Real bug found via Flash Review on this same change: a naive recursive
    "**" branch with no memoization forks into len(candidate_segments)+1
    calls, and a pattern with several "**" segments multiplies that
    branching at every level - exponential in the number of "**" segments.
    ignored_paths comes from the scanned repo's own .aletheore.json,
    untrusted input by design, so a crafted config is a real
    denial-of-service vector - confirmed directly, a 10x"**" pattern
    against a 25-segment path took ~60s before this fix. Memoizing by
    (pattern index, candidate index) - scoped to this one call, not a
    module-level cache, so it can't grow across unrelated calls - bounds
    the whole match to O(len(pattern_segments) * len(candidate_segments))
    states.
    """
    memo: dict[tuple[int, int], bool] = {}

    def match(pi: int, ci: int) -> bool:
        key = (pi, ci)
        cached = memo.get(key)
        if cached is not None:
            return cached
        if pi == len(pattern_segments):
            result = True
        else:
            head = pattern_segments[pi]
            if head == "**":
                result = any(
                    match(pi + 1, ci + skip) for skip in range(len(candidate_segments) - ci + 1)
                )
            elif ci == len(candidate_segments):
                result = False
            else:
                result = fnmatch.fnmatch(candidate_segments[ci], head) and match(pi + 1, ci + 1)
        memo[key] = result
        return result

    return match(0, 0)


_BRACES = re.compile(r"\{([^{}]*,[^{}]*)\}")
_MAX_GLOB_VARIANTS = 1024


def path_glob_matcher(glob: str) -> Callable[[str], bool]:
    """A test for whether a repo-relative path matches `glob`, for globs a person or an agent types.

    `**` crosses directories at any depth, none included, so `src/**/*.py` is every Python file under src. (PurePath.match
    reads `**` as exactly one directory before Python 3.13, which left files out without saying so.) A directory means
    everything below it, `{a,b}` is expanded, and `app/[id]/*` also matches a directory really named `[id]`. Whatever
    PurePath.match accepts still matches: `src/*.py` finds `web/src/d.py` too."""
    variants = [glob.strip().removeprefix("./")]
    expanded: list[str] = []
    while variants:
        variant = variants.pop()
        braces = _BRACES.search(variant)
        if len(variants) + len(expanded) >= _MAX_GLOB_VARIANTS:
            # Matching only some of the alternatives would drop files without saying so.
            raise re.error(f"path_glob has more than {_MAX_GLOB_VARIANTS} brace alternatives")
        if braces is None:
            expanded.append(variant)
            continue
        variants.extend(variant[:braces.start()] + option + variant[braces.end():] for option in braces.group(1).split(","))
    expanded.append(glob.strip().removeprefix("./"))  # a file really named `{a,b}.py`
    patterns = [p for variant in expanded for p in {variant, variant.replace("[", "[[]")} if p.strip("/")]
    return lambda rel_path: is_ignored(rel_path, patterns) or any(PurePath(rel_path).match(p) for p in patterns)


def is_ignored(rel_path: str, patterns: list[str]) -> bool:
    """rel_path is repo-root-relative, forward-slash separated (as_posix()).

    Gitignore-style anchoring (per this module's own design spec, which
    calls these "gitignore-style glob patterns"): a pattern containing a
    "/" anywhere but a lone trailing character is anchored to the repo
    root and only ever checked from position 0; a bare pattern with no
    "/" (or only a trailing one) is unanchored and matches at any depth,
    not just at the repo root.

    Real bug found via audit: the previous implementation always anchored
    every pattern to the root regardless of whether it contained a "/" -
    confirmed directly, a plain "vendor" pattern (this function's own
    docstring's example of something that should "exclude everything
    under vendor/") excluded a root-level vendor/ directory but not a
    nested one (e.g. "packages/some-lib/vendor/file.go"), the opposite of
    gitignore's own documented unanchored-bare-name behavior this module
    is explicitly designed to follow. A pattern matches if it equals the
    whole path, or a parent-directory prefix of it (from the root for an
    anchored pattern, from anywhere for an unanchored one) - so "vendor/**"
    (anchored) or plain "vendor" (unanchored) both exclude everything
    under a vendor/ directory without every file inside needing to match
    individually, "vendor/**" only at the repo root, "vendor" at any
    depth.
    """
    if not patterns:
        return False
    path_segments = rel_path.split("/")
    for pattern in patterns:
        body = pattern[:-1] if pattern.endswith("/") else pattern
        anchored = pattern.startswith("/") or "/" in body
        pattern_segments = pattern.strip("/").split("/")
        starts = (0,) if anchored else range(len(path_segments))
        if any(_segments_match(pattern_segments, path_segments[start:]) for start in starts):
            return True
    return False
