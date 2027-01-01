import json
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import stat
import subprocess  # nosec B404 - invokes the located Semgrep CLI with shell=False
import tempfile
import time
from pathlib import Path

import certifi
import yaml

from aletheore.subprocess_utils import command_argv
from aletheore.static_analysis._exclusions import excluded_dir_names, filter_findings
from aletheore.safe_io import read_bytes_or_none
from aletheore.static_analysis.source_normalization import (
    escape_jsx_url_attribute_ampersands,
    normalize_javascript_html_comment_regexes,
    mask_typescript_type_star_exports,
    mask_typescript_variance_annotations,
)

# Matches the real, live-verified invocation from tonight's evaluation
# (docs/audits/deterministic_scanner_evaluation.md): `--config=auto` pulls
# Semgrep's community registry (1074 rules loaded against a real Go repo,
# no login required for the public ruleset) - confirmed working without any
# API key. Our own custom rules (oauth-state-not-random.yaml and anything
# added alongside it) load from the sibling semgrep_rules/ dir via a second
# --config, which Semgrep merges rather than replaces.
logger = logging.getLogger(__name__)

_CUSTOM_RULES_DIR = Path(__file__).parent / "semgrep_rules"
_TAINT_MODELS_PATH = Path(__file__).with_name("taint_models.yaml")

# Real-repository runs can take much longer than a file-count estimate suggests:
# a 1,596-file Go repository took 585s for the local catalog. Do not impose an
# outer Semgrep deadline. Per-rule timeouts and visible omission reporting bound
# individual checks while allowing the whole repository pass to finish.
# Semgrep's detected-core default caused wall-clock contention between taint
# fixpoints on a 4,397-file Django checkout: 8 fixpoint timeout events (2
# surfaced as errors) at the default job count versus none with four workers,
# with the latter completing slightly sooner (239s vs 247s). Bound parallel
# rule/file work so large repositories retain rule-level time for each job.
SEMGREP_MAX_JOBS = 4
# Semgrep applies this per rule/file pair. Keep its per-file rule timeout
# explicit so a rule that cannot finish is reported as a partial result,
# rather than silently losing coverage behind Semgrep's implicit default.
# A pinned public TypeScript monorepo hit one repeatable taint fixpoint timeout
# at 10s (`open-redirect-javascript-hint` in a large adapter file). Give each
# rule/file pair twice that budget; timeouts still surface as skipped coverage.
SEMGREP_RULE_TIMEOUT_SECONDS = 20
SEMGREP_TIMEOUT_THRESHOLD = 3

# Semgrep's own three-level severity (ERROR/WARNING/INFO) has no
# blocker/critical split, so ERROR is mapped to "critical" rather than
# "blocker" - "blocker" is reserved for a tool (SonarQube) that actually
# distinguishes the two. This is the draft severity/type mapping the
# integration scope doc flagged as a real judgment call worth a second
# look, not a settled taxonomy - revisit if it misranks real findings once
# results start flowing through PR review.
_SEVERITY_MAP = {"ERROR": "critical", "WARNING": "major", "INFO": "minor"}
_NATIVE_GRAPH_RULE_IDS = {"java-raw-html-printer-parameter"}

# Semgrep rule metadata.category is a free-text field maintained per-rule by
# rule authors, not a closed enum - this covers the values actually seen in
# the registry's own rule set. Anything else (including a missing category)
# falls back to "bug", the safest default for a rule flagging real code
# behavior rather than a style/security concern specifically.
_CATEGORY_TYPE_MAP = {
    "security": "vulnerability",
    "correctness": "bug",
    "best-practice": "code_smell",
    "maintainability": "code_smell",
    "performance": "bug",
    "portability": "bug",
    "compatibility": "bug",
}
_CATEGORY_COUNT_BUCKETS = {
    "security", "correctness", "supply-chain", "performance", "portability", "reliability",
}


_SEMGREP_CACHE_KIND = "semgrep-custom-rules"
_SEMGREP_CACHE_MAX_MISSING_FILES = 1000
_SEMGREP_CACHE_MAX_TARGET_BYTES = 96_000


def _repo_has_java_files(repo_path: Path) -> bool:
    """Say whether the repository holds a Java file outside excluded folders.

    The Java call-graph enrichment builds a whole call graph, so it only runs
    when there is Java to look at.
    """
    root = repo_path.resolve()
    excluded = set(excluded_dir_names(root))
    for _dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [name for name in dirnames if name not in excluded]
        if any(filename.endswith(".java") for filename in filenames):
            return True
    return False


def _cache_candidate_files(repo_path: Path) -> list[tuple[Path, str]]:
    """List regular files that can be supplied to a targeted Semgrep run.

    Unlike secrets.iter_all_files, this deliberately keeps large files in the
    candidate set. The shared cache hashes files incrementally without a
    per-file size cap, so large-file results can be reused safely too. Semgrep
    still applies its own gitignore/semgrepignore selection when these explicit
    paths are passed.
    """
    from aletheore.repo_config import is_ignored, load_repo_config

    root = repo_path.resolve()
    ignored_paths = load_repo_config(root)["ignored_paths"]
    excluded = set(excluded_dir_names(root))
    jobs: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        directory = Path(dirpath)
        try:
            relative_dir = directory.relative_to(root).as_posix()
        except ValueError:
            dirnames[:] = []
            continue
        parent = "" if relative_dir == "." else relative_dir + "/"
        dirnames[:] = [
            name for name in dirnames
            if name not in excluded and not is_ignored(parent + name, ignored_paths)
        ]
        for filename in filenames:
            full_path = directory / filename
            relative_path = (parent + filename).replace("\\", "/")
            if is_ignored(relative_path, ignored_paths):
                continue
            try:
                if not stat.S_ISREG(full_path.lstat().st_mode):
                    continue
            except OSError:
                continue
            jobs.append((full_path, relative_path))
    return jobs


def _semgrep_cache_version(binary: str, repo_path: Path) -> str | None:
    """Hash all local inputs that can change custom-rule results or target selection."""
    try:
        version_result = subprocess.run(  # nosec B603 - located executable and fixed version argument
            command_argv(binary, "--disable-version-check", "--version"), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if version_result.returncode != 0 or not version_result.stdout.strip():
        return None

    hasher = hashlib.sha256()
    hasher.update(version_result.stdout.strip().encode("utf-8"))
    code_dependencies = [
        Path(__file__),
        Path(__file__).with_name("_exclusions.py"),
        Path(__file__).parents[1] / "repo_config.py",
        Path(__file__).parents[1] / "file_cache.py",
        Path(__file__).with_name("taint_models.py"),
        Path(__file__).with_name("java_crypto_config.py"),
        _TAINT_MODELS_PATH,
        *_CUSTOM_RULES_DIR.glob("*.yaml"),
    ]
    for path in code_dependencies:
        try:
            hasher.update(path.name.encode("utf-8"))
            hasher.update(path.read_bytes())
        except OSError:
            return None

    # Semgrep target selection and the repository's own ignored-path policy
    # can change without any source file changing. Include every relevant
    # ignore/config file so cached findings cannot survive a config edit.
    config_names = {".gitignore", ".semgrepignore", ".semgrep.yml", ".semgrep.yaml", "semgrep.yml", "semgrep.yaml"}
    try:
        for path in _cache_candidate_files(repo_path):
            if Path(path[1]).name not in config_names and path[1] != ".aletheore.json":
                continue
            candidate = path[0]
            hasher.update(path[1].encode("utf-8"))
            hasher.update(candidate.read_bytes())
    except OSError:
        return None
    return hasher.hexdigest()


def _prepare_semgrep_cache(repo_path: Path, binary: str) -> dict | None:
    """Read per-file custom-rule hits from the trusted local file cache, if enabled."""
    from aletheore.file_cache import content_hashes, open_cache

    cache = open_cache(repo_path)
    if cache is None:
        return None
    try:
        version = _semgrep_cache_version(binary, repo_path)
        if version is None:
            return None
        jobs = _cache_candidate_files(repo_path)
        digests = content_hashes([path for path, _relative in jobs])
        relative_hashes = {
            relative: digests[path]
            for path, relative in jobs
            if digests.get(path) is not None
        }
        try:
            hits = cache.get_many(_SEMGREP_CACHE_KIND, version, relative_hashes)
        except (OSError, sqlite3.Error, ValueError):
            hits = {}
        # Reject malformed cache entries instead of allowing a stale or
        # truncated payload to distort scanner output.
        hits = {
            relative: value for relative, value in hits.items()
            if isinstance(value, list) and all(isinstance(item, dict) for item in value)
        }
        missing = [
            (path, relative) for path, relative in jobs
            if relative not in hits
        ]
        target_bytes = sum(len(os.fsencode(path)) + 1 for path, _relative in missing)
        incremental = (
            bool(hits)
            and len(missing) <= _SEMGREP_CACHE_MAX_MISSING_FILES
            and target_bytes <= _SEMGREP_CACHE_MAX_TARGET_BYTES
            and len(missing) <= max(10, len(jobs) // 4)
        )
        return {
            "version": version,
            "jobs": jobs,
            "hashes": relative_hashes,
            "hits": hits,
            "missing": missing,
            "incremental": incremental,
        }
    finally:
        cache.close()


def _cache_custom_results(repo_path: Path, plan: dict, payload: dict, custom_rule_ids: set[str]) -> None:
    """Persist only complete per-file custom-rule results whose bytes stayed stable."""
    from aletheore.file_cache import _hash_one, open_cache

    if not plan or not isinstance(payload.get("paths"), dict):
        return
    scanned = payload["paths"].get("scanned")
    if not isinstance(scanned, list):
        return
    jobs_by_relative = {relative: path for path, relative in plan["jobs"]}
    findings_by_path: dict[str, list[dict]] = {}
    for item in payload.get("results", []):
        if not isinstance(item, dict):
            continue
        short_id = str(item.get("check_id") or "").rsplit(".", 1)[-1]
        if short_id not in custom_rule_ids:
            continue
        relative = _relative_path(str(item.get("path") or ""), repo_path)
        # Store a relative path so a local checkout can move and reopen its cache.
        normalized = dict(item)
        normalized["path"] = relative
        findings_by_path.setdefault(relative, []).append(normalized)

    errors = payload.get("errors") or []
    if any(
        isinstance(error, dict) and not (isinstance(error.get("path"), str) and error.get("path"))
        for error in errors
    ):
        return
    incomplete_paths = {
        _relative_path(str(error.get("path")), repo_path)
        for error in errors
        if isinstance(error, dict) and isinstance(error.get("path"), str) and error.get("path")
    }
    entries: dict[str, tuple[str, object]] = {}
    for raw_path in scanned:
        if not isinstance(raw_path, str):
            continue
        relative = _relative_path(raw_path, repo_path)
        if relative in incomplete_paths:
            continue
        source = jobs_by_relative.get(relative)
        digest = plan["hashes"].get(relative)
        if source is None or digest is None or _hash_one(source) != digest:
            continue
        entries[relative] = (digest, findings_by_path.get(relative, []))

    cache = open_cache(repo_path)
    if cache is None:
        return
    try:
        cache.put_many(
            _SEMGREP_CACHE_KIND,
            plan["version"],
            entries,
            keep={relative for _path, relative in plan["jobs"]},
        )
    except (OSError, sqlite3.Error):
        pass
    finally:
        cache.close()


def _relative_path(raw_path: str, repo_path: Path) -> str:
    # Real bug found on Windows CI: str(Path(...)) renders with the OS's
    # native separator - a backslash-joined path on Windows - while every
    # other path in this codebase's evidence (module paths via graph.py's
    # _rel(), secrets.py's iter_all_files, mcp_server.py's _search_files)
    # uses .as_posix() specifically so paths are comparable and joinable
    # regardless of the scanning host's OS. A finding's path here gets
    # compared against those forward-slash paths elsewhere (evidence
    # lookups, MCP tool target matching) and sent as-is to the GitHub
    # Checks API for PR annotations, which - like git itself - always uses
    # forward slashes; a backslash path silently fails every one of those
    # comparisons instead of raising anything.
    try:
        return Path(raw_path).resolve().relative_to(repo_path.resolve()).as_posix()
    except (ValueError, OSError, RuntimeError):
        return raw_path


_TEST_DIRECTORY_NAMES = frozenset({"test", "tests", "__test__", "__tests__", "spec", "specs"})
_TEST_FILE_PATTERNS = (
    re.compile(r"(?:^|[._-])tests?(?:[._-]|$)", re.IGNORECASE),
    re.compile(r"(?:^|[._-])specs?(?:[._-]|$)", re.IGNORECASE),
)
_CAMEL_TEST_SUFFIXES = re.compile(r"(?:Test|Tests|Spec|Specs)$")
_CAMEL_TEST_PREFIXES = re.compile(r"^(?:Test|Spec)[A-Z_]")


def _is_test_source(path: str) -> bool:
    """Recognize conventional test paths without matching words like `contest`."""
    normalized = path.replace("\\", "/")
    parts = [part.lower() for part in normalized.split("/") if part]
    if any(part in _TEST_DIRECTORY_NAMES for part in parts[:-1]):
        return True
    original_filename = normalized.split("/")[-1] if normalized else ""
    stem = Path(original_filename).stem
    return (
        any(pattern.search(stem) for pattern in _TEST_FILE_PATTERNS)
        or bool(_CAMEL_TEST_SUFFIXES.search(stem))
        or bool(_CAMEL_TEST_PREFIXES.search(stem))
    )


def _inline_test_spans(repo_path: Path, relative_path: str) -> list[tuple[int, int]]:
    """Return line spans for test functions/modules embedded in source files."""
    from tree_sitter import Parser

    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
    from aletheore.static_analysis.test_assertion_scanner import (
        _FUNCTION_NODES,
        _function_name,
        _is_test_node,
    )
    from aletheore.source_io import read_source_bytes

    path = repo_path / relative_path
    info = LANGUAGE_BY_EXTENSION.get(path.suffix.lower())
    if info is None:
        return []
    language, grammar = info
    try:
        source = read_source_bytes(path)
    except OSError:
        return []
    tree = Parser(grammar).parse(source)
    if tree.root_node.has_error:
        return []

    spans: list[tuple[int, int]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        is_test = False
        if node.type in _FUNCTION_NODES or (language == "ruby" and node.type in {"block", "do_block"}):
            is_test = _is_test_node(node, source, language, _function_name(node, source))
            if language == "ruby" and node.type in {"block", "do_block"}:
                parent = node.parent
                method = parent.child_by_field_name("method") if parent is not None else None
                if method is not None:
                    is_test = is_test or source[method.start_byte:method.end_byte] in {b"it", b"specify"}
        elif language == "rust" and node.type == "mod_item":
            prefix = source[max(0, node.start_byte - 384):node.start_byte].decode("utf-8", errors="ignore")
            is_test = bool(re.search(r"#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]", prefix))
        if is_test:
            spans.append((node.start_point[0] + 1, node.end_point[0] + 1))
        stack.extend(reversed(node.named_children))
    return spans


_TEST_DIRECTORY_HINT_RULE = "test-network-or-clock-dependency"
_TEST_HINT_EXTENSIONS = frozenset({
    ".c", ".cc", ".cpp", ".cs", ".cxx", ".go", ".h", ".java", ".js",
    ".jsx", ".kt", ".php", ".py", ".rb", ".rs", ".swift", ".ts", ".tsx",
})


def _run_test_directory_hint_scan(
    binary: str, repo_path: Path, timeout: int | None
) -> tuple[dict | None, str | None]:
    """Scan conventional test directories despite Semgrep's built-in exclusions.

    Semgrep excludes `test/`, `tests/`, and `spec/` trees before rule-level
    `paths.include` filters are applied. Stage hard links under neutral test
    filenames and run only H6 so test-only findings remain available without
    changing the repository's ignore behavior for other rules.
    """
    from aletheore.repo_config import is_ignored, load_repo_config

    ignored_names = set(excluded_dir_names(repo_path))
    ignored_paths = load_repo_config(repo_path)["ignored_paths"]
    candidates: list[tuple[Path, str]] = []
    for path in repo_path.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(repo_path).as_posix()
        parts = relative.split("/")
        if ignored_names.intersection(parts) or is_ignored(relative, ignored_paths):
            continue
        if not any(part.lower() in _TEST_DIRECTORY_NAMES for part in parts[:-1]):
            continue
        if path.suffix.lower() not in _TEST_HINT_EXTENSIONS:
            continue
        candidates.append((path, relative))
    if not candidates:
        return None, None

    with tempfile.TemporaryDirectory(prefix="aletheore-test-hints-") as temp_dir:
        stage = Path(temp_dir)
        original_by_staged: dict[str, Path] = {}
        for index, (source, _relative) in enumerate(candidates):
            staged = stage / f"test_{index}{source.suffix.lower()}"
            try:
                os.link(source, staged)
            except OSError:
                try:
                    shutil.copyfile(source, staged)
                except OSError as exc:
                    return None, f"could not stage test source {source}: {exc}"
            original_by_staged[str(staged)] = source

        payload, error = _run_semgrep_payload(
            binary,
            [str(_CUSTOM_RULES_DIR / f"{_TEST_DIRECTORY_HINT_RULE}.yaml")],
            [str(stage)],
            repo_path,
            timeout,
        )
        if error or payload is None:
            return None, error or "Semgrep produced no test-directory hint payload"
        for section in ("results", "errors"):
            entries = payload.get(section)
            if not isinstance(entries, list):
                continue
            for item in entries:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                    continue
                original = original_by_staged.get(item["path"])
                if original is not None:
                    item["path"] = str(original)
        paths = payload.get("paths")
        if isinstance(paths, dict):
            scanned = paths.get("scanned")
            if isinstance(scanned, list):
                paths["scanned"] = [
                    str(original_by_staged.get(item, item)) if isinstance(item, str) else item
                    for item in scanned
                ]
        return payload, None


def _normalize_cwe(value: object) -> list[str]:
    """Extract canonical CWE identifiers from Semgrep's scalar or list metadata."""
    values = value if isinstance(value, list) else [value]
    identifiers: list[str] = []
    for item in values:
        if not isinstance(item, (str, int)):
            continue
        for number in re.findall(r"\bCWE-(\d+)\b", str(item), re.IGNORECASE):
            identifier = f"CWE-{number}"
            if identifier not in identifiers:
                identifiers.append(identifier)
    return identifiers


def _custom_rule_metadata() -> dict[str, dict]:
    """Load only rule evidence metadata needed to normalize custom findings."""
    rules: dict[str, dict] = {}
    try:
        model_document = yaml.safe_load(_TAINT_MODELS_PATH.read_text(encoding="utf-8")) or {}
        models = model_document.get("models") or {}
    except (yaml.YAMLError, OSError):
        models = {}
    if not isinstance(models, dict):
        models = {}
    for yaml_file in _CUSTOM_RULES_DIR.glob("*.yaml"):
        try:
            data = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError):
            continue
        for rule in (data or {}).get("rules", []):
            rule_id = rule.get("id")
            if rule_id:
                metadata = rule.get("metadata") or {}
                if not isinstance(metadata, dict):
                    metadata = {}
                mode = str(rule.get("mode", "")).strip().lower()
                evidence_type = metadata.get("evidence_type")
                if evidence_type not in {"confirmed_flow", "dangerous_api_variable_input"}:
                    evidence_type = "confirmed_flow" if mode == "taint" else None
                source_models = metadata.get("taint_source_models")
                request_input_flow = (
                    mode == "taint"
                    and isinstance(source_models, list)
                    and bool(source_models)
                    and not rule.get("pattern-sources")
                    and all(
                        isinstance(model_name, str)
                        and isinstance(models.get(model_name), dict)
                        and models[model_name].get("source_context") == "request_input"
                        for model_name in source_models
                    )
                )
                rules[rule_id] = {
                    "evidence_type": evidence_type,
                    "request_input_flow": request_input_flow,
                }
    return rules


def _custom_rule_ids() -> set[str]:
    # Retain the small helper for callers/tests that only need normalized IDs.
    return set(_custom_rule_metadata())


def _clean_rule_id(check_id: str, custom_rule_ids: set[str]) -> str:
    # Real bug found live: Semgrep namespaces a LOCAL (non-registry) rule's
    # check_id by dot-joining the full path it was loaded from (confirmed:
    # loading semgrep_rules/ by its absolute path produced
    # "Users.arihantkaul.Documents.GitHub.Veridion.src.aletheore.static_
    # analysis.semgrep_rules.oauth-state-not-random" - unusable in a PR
    # comment). The rule's own short `id:` from its YAML always survives as
    # check_id's final dot-segment regardless of path depth, so any
    # check_id ending in one of our own known custom rule ids gets
    # rewritten to just that id. Registry rule ids (already clean, already
    # dotted on purpose, e.g. "go.lang.security.audit.xss.import-text-
    # template...") are left exactly as Semgrep produced them.
    last_segment = check_id.rsplit(".", 1)[-1]
    return last_segment if last_segment in custom_rule_ids else check_id


def _filter_proven_dead_java_findings(results: list[dict], repo_path: Path) -> list[dict]:
    """Drop Java taint hits whose only local flow assignment is proven dead.

    This is intentionally limited to a structural proof implemented by
    java_constant_branch. Parse failures, unsupported syntax, and ambiguous
    writes preserve the original Semgrep finding.
    """
    from aletheore.static_analysis.java_constant_branch import finding_uses_only_proven_dead_java_input

    root = repo_path.resolve()
    filtered: list[dict] = []
    removed = 0
    for item in results:
        if not isinstance(item, dict) or str(item.get("check_id") or "").rsplit(".", 1)[-1] not in {
            "sql-injection-java-hint", "jvm-ldap-injection", "java-xss-taint",
            "java-xpath-injection",
            "path-traversal-java-hint", "java-graph-route-path-traversal",
            "java-runtime-exec-command-injection",
        }:
            filtered.append(item)
            continue
        raw_path = item.get("path")
        line = (item.get("start") or {}).get("line")
        if not isinstance(raw_path, str) or not isinstance(line, int) or line < 1:
            filtered.append(item)
            continue
        relative = _relative_path(raw_path, root)
        candidate = Path(relative)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            filtered.append(item)
            continue
        sink_method_names = (
            {"evaluate", "compile"}
            if str(item.get("check_id") or "").rsplit(".", 1)[-1] == "java-xpath-injection"
            else None
        )
        xss_output_only = str(item.get("check_id") or "").rsplit(".", 1)[-1] == "java-xss-taint"
        if candidate.suffix.lower() != ".java" or not finding_uses_only_proven_dead_java_input(
            candidate, line, sink_method_names=sink_method_names,
            xss_output_only=xss_output_only,
        ):
            filtered.append(item)
            continue
        removed += 1
    if removed:
        logger.debug("suppressed %s Java finding(s) proven to flow only from constant-dead branches", removed)
    return filtered


def _filter_proven_python_path_containment_findings(results: list[dict], repo_path: Path) -> list[dict]:
    """Drop Python path hits only when resolved root containment is proven."""
    from aletheore.static_analysis.python_path_containment import finding_uses_proven_python_path_containment

    root = repo_path.resolve()
    filtered: list[dict] = []
    for item in results:
        if not isinstance(item, dict) or str(item.get("check_id") or "").rsplit(".", 1)[-1] != "path-traversal-python-hint":
            filtered.append(item)
            continue
        raw_path = item.get("path")
        line = (item.get("start") or {}).get("line")
        if not isinstance(raw_path, str) or not isinstance(line, int) or line < 1:
            filtered.append(item)
            continue
        candidate = Path(_relative_path(raw_path, root))
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            filtered.append(item)
            continue
        if candidate.suffix.lower() != ".py" or not finding_uses_proven_python_path_containment(candidate, line):
            filtered.append(item)
            continue
        # The matching taint finding is fully contained, so the ordinary review
        # hint would be redundant. Other Python sinks on the same line remain
        # separate Semgrep results and are checked independently.
    return filtered


def _filter_proven_java_crypto_config_findings(results: list[dict], repo_path: Path) -> list[dict]:
    """Drop ECB fallback hints only when a unique local Java properties override proves a safe mode."""
    from aletheore.static_analysis.java_crypto_config import finding_uses_proven_safe_java_crypto_override

    root = repo_path.resolve()
    filtered: list[dict] = []
    removed = 0
    for item in results:
        if not isinstance(item, dict) or str(item.get("check_id") or "").rsplit(".", 1)[-1] != "weak-crypto-ecb":
            filtered.append(item)
            continue
        raw_path = item.get("path")
        line = (item.get("start") or {}).get("line")
        if not isinstance(raw_path, str) or not isinstance(line, int) or line < 1:
            filtered.append(item)
            continue
        relative = _relative_path(raw_path, root)
        candidate = Path(relative)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate = candidate.resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            filtered.append(item)
            continue
        if candidate.suffix.lower() != ".java" or not finding_uses_proven_safe_java_crypto_override(candidate, line, root):
            filtered.append(item)
            continue
        removed += 1
    if removed:
        logger.debug("suppressed %s Java ECB fallback finding(s) with a unique safe properties override", removed)
    return filtered


_DISABLE_ENV = "ALETHEORE_DISABLE_SEMGREP"
_FALSE_VALUES = {"", "0", "false", "no", "off"}


def _semgrep_disabled() -> bool:
    return os.environ.get(_DISABLE_ENV, "").strip().lower() not in _FALSE_VALUES


def _semgrep_command(
    binary: str, configs: list[str], targets: list[str], repo_path: Path,
    project_root: Path | None = None,
    *, rule_timeout_seconds: int | None = None,
) -> list[str]:
    command = [binary]
    for config in configs:
        if config == "auto":
            command.append("--config=auto")
        else:
            command += ["--config", config]
    command += [
        # Version/banner checks perform an unrelated network request and can
        # stall scanner startup for minutes on restricted hosts. Rule registry
        # resolution (when `auto` is configured) remains enabled independently.
        "--disable-version-check",
        "--jobs", str(min(SEMGREP_MAX_JOBS, os.cpu_count() or 1)),
        "--timeout", str(rule_timeout_seconds or SEMGREP_RULE_TIMEOUT_SECONDS),
        "--timeout-threshold", str(SEMGREP_TIMEOUT_THRESHOLD),
        # Scan large source files too; Semgrep's 1 MB target default silently
        # omits generated-but-readable code and data-backed source files.
        # Per-rule timeouts and the scanner's scaled process timeout still
        # bound work and make incomplete analysis visible.
        "--max-target-bytes", "0",
        "--json", "--quiet",
        # The scanned repository must not choose what Semgrep looks at: without these, a hostile .semgrepignore or
        # .gitignore (`*`, or the vulnerable file's name) silently removes files from a directory scan.
        "--no-git-ignore", "--x-ignore-semgrepignore-files",
    ]
    # The registry's auto config rejects --metrics=off; local-only runs have
    # no such constraint and should not emit usage metrics.
    if "auto" not in configs:
        command.append("--metrics=off")
    if project_root is not None:
        command += ["--project-root", str(project_root)]
    command += targets
    for name in excluded_dir_names(repo_path):
        command.append(f"--exclude={name}")
    return command


def _include_fixpoint_timeouts_as_errors(payload: dict) -> None:
    """Promote Semgrep's profile-only taint timeouts into visible omissions.

    Semgrep versions including 1.177.0 record some taint fixpoint timeouts only under
    ``time.fixpoint_timeouts`` and omits them from the normal ``errors`` list.
    Those files are incomplete and must be reported and excluded from the
    per-file result cache just like ordinary per-rule timeout errors.
    """
    errors = payload.get("errors")
    if not isinstance(errors, list):
        errors = []
        payload["errors"] = errors
    existing = {
        (error.get("path"), error.get("rule_id"))
        for error in errors
        if isinstance(error, dict)
    }
    timing = payload.get("time")
    fixpoint_timeouts = timing.get("fixpoint_timeouts", []) if isinstance(timing, dict) else []
    if not isinstance(fixpoint_timeouts, list):
        return

    for timeout in fixpoint_timeouts:
        if not isinstance(timeout, dict):
            continue
        message = str(timeout.get("message") or "Semgrep taint fixpoint timed out")
        match = re.search(r"\[rules:\s*(\d+),\s*first:\s*([^\]]+)\]", message)
        rule_count = int(match.group(1)) if match else 1
        rule_id = match.group(2).strip() if match else "unknown rule"
        location = timeout.get("location")
        path = location.get("path") if isinstance(location, dict) else None
        if (path, rule_id) in existing:
            continue
        detail = (
            f"{rule_count} taint rules hit a fixpoint timeout (first: {rule_id})"
            if rule_count > 1
            else message
        )
        errors.append({"type": "Timeout", "rule_id": rule_id, "path": path, "message": detail})
        existing.add((path, rule_id))


def _run_semgrep_payload(
    binary: str, configs: list[str], targets: list[str], repo_path: Path, timeout: int | None,
    project_root: Path | None = None,
    *, rule_timeout_seconds: int | None = None,
) -> tuple[dict | None, str | None]:
    command = _semgrep_command(
        binary, configs, targets, repo_path, project_root,
        rule_timeout_seconds=rule_timeout_seconds,
    )
    # Semgrep's OCaml TLS stack can start with an empty trust store on macOS
    # and some minimal containers even when Python's certifi bundle is
    # installed. It fails before local-only rules run, so registry fallback
    # cannot recover. Give it the same maintained CA bundle used by the rest
    # of this package unless the caller explicitly selected a trust store.
    environment = os.environ.copy()
    if not environment.get("SSL_CERT_FILE") and not environment.get("SSL_CERT_DIR"):
        environment["SSL_CERT_FILE"] = certifi.where()
    # Semgrep's default ~/.semgrep/semgrep.log may be unwritable in hosted
    # workers and sandboxed developer environments. Keep diagnostics on stderr
    # and structured JSON; respect an explicit log destination from the caller.
    if not environment.get("SEMGREP_LOG_FILE"):
        environment["SEMGREP_LOG_FILE"] = os.devnull
    try:
        result = subprocess.run(
            command_argv(*command, cwd=repo_path),  # nosec B603 - absolute tool, validated argv; unsupported batch launchers rejected
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=repo_path,
            env=environment,
        )
    except subprocess.TimeoutExpired:
        return None, f"semgrep timed out after {timeout}s"
    except OSError as exc:
        return None, f"semgrep failed to run: {exc}"
    if result.returncode not in (0, 1, 2):
        return None, f"semgrep exited {result.returncode}: {(result.stderr or result.stdout)[-500:]}"
    if not result.stdout.strip():
        return None, f"semgrep exited {result.returncode} without any output: {(result.stderr or '')[-500:]}"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, f"semgrep produced unparseable output: {(result.stderr or '')[:300]}"
    if not isinstance(payload, dict):
        return None, f"semgrep produced a non-object report: {type(payload).__name__}"
    if not isinstance(payload.get("results"), (list, type(None))):
        return None, "semgrep produced a report whose result list is not a list"
    errors = payload.get("errors")
    if result.returncode == 2 and (not isinstance(errors, list) or not errors):
        return None, f"semgrep exited 2 without structured scan errors: {(result.stderr or result.stdout)[-500:]}"
    _include_fixpoint_timeouts_as_errors(payload)
    return payload, None


def _retry_local_fixpoint_timeout_files(
    binary: str,
    custom_rules_config: Path,
    repo_path: Path,
    timeout: int | None,
    payload: dict,
    custom_rule_ids: set[str],
) -> dict:
    """Retry locally incomplete files without unrelated rules competing for time.

    Semgrep can exhaust taint fixpoint work on a file during a broad parallel
    catalog pass even though the same file and rules finish when isolated. A
    targeted full-local-catalog retry recovers those findings while retaining
    any errors the retry itself cannot resolve.
    """
    errors = payload.get("errors")
    if not isinstance(errors, list):
        return payload
    timed_out_paths: set[str] = set()
    for error in errors:
        if not isinstance(error, dict) or _semgrep_error_type(error) != "timeout":
            continue
        rule_id = str(error.get("rule_id") or "").rsplit(".", 1)[-1]
        raw_path = error.get("path")
        if rule_id not in custom_rule_ids or not isinstance(raw_path, str) or not raw_path:
            continue
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = repo_path / candidate
        try:
            resolved = candidate.resolve()
            resolved.relative_to(repo_path.resolve())
        except (OSError, ValueError):
            continue
        timed_out_paths.add(str(resolved))

    if not timed_out_paths:
        return payload

    results = payload.get("results")
    if not isinstance(results, list):
        results = []
    retry_errors: list[dict] = []
    retried: set[str] = set()
    scanned = {
        item for item in ((payload.get("paths") or {}).get("scanned") or [])
        if isinstance(item, str)
    }
    for raw_path in sorted(timed_out_paths):
        retry_payload, retry_error = _run_semgrep_payload(
            binary, [str(custom_rules_config)], [raw_path], repo_path, timeout,
        )
        if retry_error or retry_payload is None:
            retry_errors.append({
                "type": "Timeout",
                "path": raw_path,
                "rule_id": "local-catalog-retry",
                "message": retry_error or "Semgrep produced no retry payload",
            })
            continue

        retried.add(raw_path)
        retry_results = retry_payload.get("results") or []
        retry_errors.extend(retry_payload.get("errors") or [])
        scanned.update((retry_payload.get("paths") or {}).get("scanned") or [])
        retry_relative_path = _relative_path(raw_path, repo_path)
        results = [
            item for item in results
            if not (
                isinstance(item, dict)
                and str(item.get("check_id") or "").rsplit(".", 1)[-1] in custom_rule_ids
                and isinstance(item.get("path"), str)
                and _relative_path(item["path"], repo_path) == retry_relative_path
            )
        ]
        results.extend(
            item for item in retry_results
            if isinstance(item, dict)
            and str(item.get("check_id") or "").rsplit(".", 1)[-1] in custom_rule_ids
        )

        # A whole-catalog retry may still starve one taint rule because other
        # rules compete for fixpoint work on the same large file. Run each
        # remaining local rule/file pair alone; successful results replace
        # only that pair, while unresolved timeout evidence stays visible.
        for timeout_error in retry_payload.get("errors") or []:
            if not isinstance(timeout_error, dict) or _semgrep_error_type(timeout_error) != "timeout":
                continue
            timed_out_rule = str(timeout_error.get("rule_id") or "").rsplit(".", 1)[-1]
            timeout_path = timeout_error.get("path")
            if timed_out_rule not in custom_rule_ids or not isinstance(timeout_path, str) or not timeout_path:
                continue
            timeout_candidate = Path(timeout_path)
            if not timeout_candidate.is_absolute():
                timeout_candidate = repo_path / timeout_candidate
            try:
                timeout_resolved = str(timeout_candidate.resolve())
            except OSError:
                continue
            if timeout_resolved != raw_path:
                continue
            isolated_rule = _custom_rule_document(custom_rules_config, timed_out_rule)
            if isolated_rule is None:
                continue
            with tempfile.TemporaryDirectory(prefix="aletheore-semgrep-timeout-") as temp_dir:
                isolated_config = Path(temp_dir) / "rule.yaml"
                isolated_config.write_text(
                    yaml.safe_dump({"rules": [isolated_rule]}, sort_keys=False, allow_unicode=True),
                    encoding="utf-8",
                )
                isolated_payload, isolated_error = _run_semgrep_payload(
                    binary, [str(isolated_config)], [raw_path], repo_path, timeout,
                    rule_timeout_seconds=max(SEMGREP_RULE_TIMEOUT_SECONDS * 3, 60),
                )
            if isolated_error or isolated_payload is None:
                continue
            pair_relative_path = _relative_path(raw_path, repo_path)
            results = [
                item for item in results
                if not (
                    isinstance(item, dict)
                    and str(item.get("check_id") or "").rsplit(".", 1)[-1] == timed_out_rule
                    and isinstance(item.get("path"), str)
                    and _relative_path(item["path"], repo_path) == pair_relative_path
                )
            ]
            results.extend(
                item for item in isolated_payload.get("results") or []
                if isinstance(item, dict)
                and str(item.get("check_id") or "").rsplit(".", 1)[-1] == timed_out_rule
            )
            retry_errors = [
                item for item in retry_errors
                if not (
                    isinstance(item, dict)
                    and _semgrep_error_type(item) == "timeout"
                    and str(item.get("rule_id") or "").rsplit(".", 1)[-1] == timed_out_rule
                    and isinstance(item.get("path"), str)
                    and _relative_path(item["path"], repo_path) == pair_relative_path
                )
            ]
            retry_errors.extend(isolated_payload.get("errors") or [])
            scanned.update((isolated_payload.get("paths") or {}).get("scanned") or [])

    remaining_errors = []
    for error in errors:
        if not isinstance(error, dict) or _semgrep_error_type(error) != "timeout":
            remaining_errors.append(error)
            continue
        rule_id = str(error.get("rule_id") or "").rsplit(".", 1)[-1]
        if rule_id not in custom_rule_ids:
            remaining_errors.append(error)
            continue
        raw_path = error.get("path")
        candidate = Path(raw_path) if isinstance(raw_path, str) else None
        if candidate is not None and not candidate.is_absolute():
            candidate = repo_path / candidate
        try:
            resolved = str(candidate.resolve()) if candidate is not None else ""
        except OSError:
            resolved = ""
        if resolved not in retried:
            remaining_errors.append(error)
    payload["results"] = results
    payload["errors"] = remaining_errors + retry_errors
    if isinstance(payload.get("paths"), dict):
        payload["paths"]["scanned"] = sorted(scanned)
    return payload


def _custom_rule_document(custom_rules_config: Path, rule_id: str) -> dict | None:
    """Return one compiled Semgrep rule from the combined local configuration."""
    try:
        document = yaml.safe_load(custom_rules_config.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return None
    rules = document.get("rules") if isinstance(document, dict) else None
    if not isinstance(rules, list):
        return None
    return next(
        (
            rule for rule in rules
            if isinstance(rule, dict) and rule.get("id") == rule_id
        ),
        None,
    )


def _semgrep_error_type(error: dict) -> str:
    value = error.get("type")
    if isinstance(value, list) and value:
        value = value[0]
    return str(value or "").casefold()


def _semgrep_result_identity(item: dict, repo_path: Path) -> tuple | None:
    """Return a stable identity for the same rule hit across parser retries."""
    check_id = item.get("check_id")
    raw_path = item.get("path")
    start = item.get("start") or {}
    end = item.get("end") or {}
    if not isinstance(check_id, str) or not check_id or not isinstance(raw_path, str):
        return None
    if not isinstance(start, dict) or not isinstance(end, dict):
        return None
    start_line, start_col = start.get("line"), start.get("col")
    end_line, end_col = end.get("line"), end.get("col")
    if not all(type(value) is int and value >= 1 for value in (start_line, start_col, end_line, end_col)):
        return None
    start_offset, end_offset = start.get("offset"), end.get("offset")
    if any(value is not None and type(value) is not int for value in (start_offset, end_offset)):
        return None
    extra = item.get("extra") or {}
    if not isinstance(extra, dict):
        extra = {}
    return (
        check_id,
        _relative_path(raw_path, repo_path),
        start_line,
        start_col,
        start_offset,
        end_line,
        end_col,
        end_offset,
        extra.get("message"),
        json.dumps(extra.get("metavars"), sort_keys=True, ensure_ascii=False),
    )


def _semgrep_error_identity(error: dict, repo_path: Path) -> tuple | None:
    """Identify one file-scoped parser/tool error across a normalized retry."""
    error_type = _semgrep_error_type(error)
    raw_path = error.get("path")
    code = error.get("code")
    if not error_type or not isinstance(raw_path, str) or not raw_path:
        return None
    if code is not None and type(code) not in (int, str):
        return None
    position = error.get("start") or error.get("location") or {}
    if not isinstance(position, dict):
        position = {}
    line = position.get("line")
    column = position.get("col", position.get("column"))
    if type(line) is not int or line < 1:
        line = None
    if type(column) is not int or column < 1:
        column = None
    message = error.get("message")
    if not isinstance(message, str):
        message = None
    return error_type, _relative_path(raw_path, repo_path), code, line, column, message


def _retry_normalized_javascript_partials(
    binary: str, configs: list[str], repo_path: Path, timeout: int | None, payload: dict,
) -> tuple[dict, str | None]:
    """Retry parser-skipped JavaScript/TypeScript after safe source normalization.

    Semgrep's parser has rejected TypeScript's non-runtime ``export type *``
    syntax in otherwise useful files, and can mistake the common HTML-comment
    sanitizing regex literal for an HTML comment. Normalize only those known
    equivalent forms. Stage normalized copies outside the repository, retain
    their original relative paths for rule path filters, then map result paths
    and offsets back to the untouched source.
    """
    errors = payload.get("errors") or []
    partials: list[tuple[dict, str, Path, bytes, tuple[tuple[tuple[int, ...], int], ...], bytes]] = []
    root = repo_path.resolve()
    for error in errors:
        if not isinstance(error, dict):
            continue
        if _semgrep_error_type(error) != "partialparsing":
            continue
        raw_path = error.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            continue
        relative = _relative_path(raw_path, repo_path)
        relative_path = Path(relative)
        suffix = relative_path.suffix.casefold()
        if relative_path.is_absolute() or ".." in relative_path.parts or suffix not in {
            ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
        }:
            continue
        source_path = root / relative_path
        try:
            if source_path.is_symlink() or not source_path.resolve().is_relative_to(root):
                continue
        except (OSError, RuntimeError):
            continue
        source = read_bytes_or_none(source_path)
        if source is None:
            continue
        normalized = mask_typescript_variance_annotations(source) if suffix in {".ts", ".tsx", ".mts", ".cts"} else source
        if suffix in {".ts", ".tsx", ".mts", ".cts"}:
            normalized = mask_typescript_type_star_exports(normalized)
        normalized, html_regex_insertions = normalize_javascript_html_comment_regexes(normalized)
        normalized, jsx_ampersand_insertions = escape_jsx_url_attribute_ampersands(normalized)
        position_transforms = tuple(
            (positions, delta)
            for positions, delta in ((html_regex_insertions, 3), (jsx_ampersand_insertions, 4))
            if positions
        )
        if normalized != source:
            partials.append((error, relative, relative_path, normalized, position_transforms, source))
    if not partials:
        return payload, None

    result_payload = dict(payload)
    try:
        with tempfile.TemporaryDirectory(prefix="aletheore-semgrep-ts-normalized-") as temp_name:
            project_root = Path(temp_name)
            path_map: dict[str, str] = {}
            targets: list[str] = []
            for _error, relative, relative_path, normalized, _transforms, _original in partials:
                staged = project_root / relative_path
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(normalized)
                path_map[str(staged.resolve())] = relative
                targets.append(str(staged))
            retry, retry_error = _run_semgrep_payload(
                binary, configs, targets, repo_path, timeout, project_root=project_root,
            )
            if retry is None or retry_error:
                return result_payload, f"normalized TypeScript retry failed: {retry_error or 'no result payload'}"

            retry_errors = retry.get("errors") or []
            unresolved: set[str] = set()
            for error in retry_errors:
                if not isinstance(error, dict):
                    unresolved.update(relative for _item, relative, _path, _source, _transforms, _original in partials)
                    continue
                raw_path = error.get("path")
                if isinstance(raw_path, str):
                    try:
                        relative = path_map.get(str(Path(raw_path).resolve()))
                    except (OSError, RuntimeError):
                        relative = None
                    if relative:
                        unresolved.add(relative)
                        error["path"] = str(root / relative)
                else:
                    unresolved.update(relative for _item, relative, _path, _source, _transforms, _original in partials)
            scanned_paths = (retry.get("paths") or {}).get("scanned") or []
            scanned = set()
            for raw_path in scanned_paths:
                if isinstance(raw_path, str):
                    try:
                        relative = path_map.get(str(Path(raw_path).resolve()))
                    except (OSError, RuntimeError):
                        relative = None
                    if relative:
                        scanned.add(relative)
            candidates = {relative for _item, relative, _path, _source, _transforms, _original in partials}
            recovered = candidates & scanned - unresolved
            retained_errors = [
                error for error in errors
                if not (
                    isinstance(error, dict)
                    and _semgrep_error_type(error) == "partialparsing"
                    and isinstance(error.get("path"), str)
                    and _relative_path(error["path"], repo_path) in recovered
                )
            ]
            merged_errors: list = []
            error_positions: dict[tuple, int] = {}
            for error in [*retained_errors, *retry_errors]:
                if not isinstance(error, dict):
                    merged_errors.append(error)
                    continue
                identity = _semgrep_error_identity(error, repo_path)
                if identity is not None and identity in error_positions:
                    # Keep the retry's mapped error, which describes the
                    # source path and parser state after normalization.
                    merged_errors[error_positions[identity]] = error
                    continue
                if identity is not None:
                    error_positions[identity] = len(merged_errors)
                merged_errors.append(error)
            result_payload["errors"] = merged_errors
            insertion_maps = {
                relative: (transforms, original)
                for _item, relative, _path, _normalized, transforms, original in partials
            }
            mapped_results = []
            for item in retry.get("results") or []:
                if not isinstance(item, dict):
                    continue
                normalized_item = dict(item)
                raw_path = normalized_item.get("path")
                if isinstance(raw_path, str):
                    try:
                        relative = path_map.get(str(Path(raw_path).resolve()))
                    except (OSError, RuntimeError):
                        relative = None
                    if relative is not None:
                        normalized_item["path"] = str(root / relative)
                        transforms, original_source = insertion_maps.get(relative, ((), b""))
                        if transforms:
                            _restore_normalized_positions(normalized_item, original_source, transforms)
                mapped_results.append(normalized_item)
            merged_results = []
            seen_results = set()
            for item in [*(payload.get("results") or []), *mapped_results]:
                if not isinstance(item, dict):
                    continue
                identity = _semgrep_result_identity(item, repo_path)
                if identity is not None and identity in seen_results:
                    continue
                if identity is not None:
                    seen_results.add(identity)
                merged_results.append(item)
            result_payload["results"] = merged_results
            paths = dict(payload.get("paths") or {})
            original_scanned = list(paths.get("scanned") or [])
            original_scanned.extend(str(root / relative) for relative in sorted(recovered))
            paths["scanned"] = list(dict.fromkeys(original_scanned))
            result_payload["paths"] = paths
    except OSError as exc:
        return result_payload, f"normalized TypeScript retry could not stage files: {type(exc).__name__}"
    return result_payload, None


def _restore_normalized_positions(
    item: dict,
    original_source: bytes,
    transforms: tuple[tuple[tuple[int, ...], int], ...],
) -> None:
    """Map Semgrep locations from escaped temporary regexes to original bytes."""
    def map_offset(normalized_offset: int, stages: tuple[tuple[tuple[int, ...], int], ...]) -> int:
        offset = normalized_offset
        for positions, delta in reversed(stages):
            shift = 0
            for position in positions:
                normalized_start = position + shift
                if offset < normalized_start:
                    break
                if offset < normalized_start + 1 + delta:
                    offset = position
                    break
                offset -= delta
                shift += delta
        return max(0, offset)

    def original_offset(normalized_offset: int) -> int:
        return map_offset(normalized_offset, transforms)

    def line_column(offset: int) -> tuple[int, int]:
        prefix = original_source[:max(0, min(offset, len(original_source)))]
        line = prefix.count(b"\n") + 1
        line_start = prefix.rfind(b"\n") + 1
        column = len(prefix[line_start:].decode("utf-8", errors="replace")) + 1
        return line, column

    insertion_lines = []
    for stage_index, (positions, delta) in enumerate(transforms):
        previous_stages = transforms[:stage_index]
        for position in positions:
            original_position = map_offset(position, previous_stages)
            insertion_lines.append((original_position, delta, *line_column(original_position)))
    insertion_lines.sort(key=lambda item: (item[2], item[3]))

    def visit(value):
        if isinstance(value, dict):
            if isinstance(value.get("line"), int) and ("offset" in value or "col" in value or "column" in value):
                offset = value.get("offset")
                if isinstance(offset, int):
                    mapped = original_offset(offset)
                    line, _original_column = line_column(mapped)
                    value["offset"] = mapped
                    value["line"] = line
                    for column_key in ("col", "column"):
                        column = value.get(column_key)
                        if not isinstance(column, int):
                            continue
                        shift = 0
                        for _position, delta, insertion_line, insertion_column in insertion_lines:
                            if line != insertion_line:
                                continue
                            normalized_column = insertion_column + shift
                            if column >= normalized_column + 1 + delta:
                                column -= delta
                                shift += delta
                            elif column >= normalized_column:
                                column = insertion_column
                        value[column_key] = column
                else:
                    line = value["line"]
                    column_key = "col" if "col" in value else "column"
                    column = value.get(column_key)
                    if isinstance(column, int):
                        shift = 0
                        for _position, delta, insertion_line, insertion_column in insertion_lines:
                            if line == insertion_line and column >= insertion_column + 1 + delta + shift:
                                column -= delta
                                shift += delta
                        value[column_key] = column
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(item)


def _run_incremental_semgrep(binary: str, repo_path: Path, timeout: int | None, plan: dict) -> tuple[dict | None, str | None]:
    """Run registry rules repository-wide and local rules only on changed files."""
    from aletheore.file_cache import _hash_one

    deadline = time.monotonic() + timeout if timeout is not None else None
    registry_payload, error = _run_semgrep_payload(binary, ["auto"], [str(repo_path)], repo_path, timeout)
    if error:
        return None, error

    # A file may be edited after the initial inventory/hash pass. Never report
    # a custom finding from the old bytes in that case: move the hit back into
    # this run's local-rule target set. The cache writer re-hashes again after
    # the local run before persisting fresh output.
    jobs_by_relative = {relative: path for path, relative in plan["jobs"]}
    changed_hits = [
        (jobs_by_relative[relative], relative)
        for relative in plan["hits"]
        if relative in jobs_by_relative
        and _hash_one(jobs_by_relative[relative]) != plan["hashes"].get(relative)
    ]
    changed_hit_paths = {relative for _path, relative in changed_hits}
    cached_results = [
        item for relative in sorted(set(plan["hits"]) - changed_hit_paths)
        for item in plan["hits"][relative]
    ]
    local_payload = {"results": [], "errors": [], "paths": {"scanned": []}}
    local_targets = plan["missing"] + changed_hits
    if local_targets:
        remaining = max(1, int(deadline - time.monotonic())) if deadline is not None else None
        targets = [str(path) for path, _relative in local_targets]
        local_payload, error = _run_semgrep_payload(
            binary,
            [str(plan.get("custom_rules_config") or _CUSTOM_RULES_DIR)],
            targets,
            repo_path,
            remaining,
        )
        if error:
            return None, error

    payload = dict(registry_payload)
    payload["results"] = list(registry_payload.get("results") or []) + cached_results + list(local_payload.get("results") or [])
    payload["errors"] = list(registry_payload.get("errors") or []) + list(local_payload.get("errors") or [])
    local_scanned = (local_payload.get("paths") or {}).get("scanned") or []
    # The cache writer uses paths.scanned as proof that *custom* rules ran on
    # those paths. Registry-only coverage is not enough: a registry-supported
    # language/file may not have been included in the local custom-rule pass.
    payload["paths"] = {"scanned": list(local_scanned)}
    return payload, None


def check_semgrep(repo_path: Path, timeout: int | None = None) -> dict:
    # An explicit, named reason instead of a scan that fails or runs for minutes: the hosted
    # scan worker sets this (see scan_worker/jobs.py), and so can anyone on a machine where
    # semgrep is too slow.
    if _semgrep_disabled():
        return {"checked": False, "reason": f"semgrep disabled ({_DISABLE_ENV} is set)", "findings": []}

    binary = shutil.which("semgrep")
    if binary is None:
        return {"checked": False, "reason": "semgrep not installed", "findings": []}
    # Resolve to an absolute path before the subprocess below switches its
    # cwd to repo_path - shutil.which() can return a path relative to a
    # relative PATH entry, which a scanned (untrusted) repo could otherwise
    # shadow with its own same-named executable (Strix security review,
    # 2026-10-15).
    binary = os.path.abspath(binary)

    has_custom_rules = any(_CUSTOM_RULES_DIR.glob("*.yaml"))
    if not has_custom_rules:
        logger.warning("semgrep custom rules not found at %s; running registry rules only", _CUSTOM_RULES_DIR)
    custom_rule_metadata = _custom_rule_metadata()
    custom_rule_ids = set(custom_rule_metadata)
    custom_rules_dir = _CUSTOM_RULES_DIR
    if has_custom_rules:
        from aletheore.static_analysis.taint_models import materialize_semgrep_rules

        try:
            custom_rules_dir = materialize_semgrep_rules(
                _CUSTOM_RULES_DIR, _TAINT_MODELS_PATH, combined_config=True,
            )
        except (OSError, ValueError, yaml.YAMLError) as exc:
            return {
                "checked": False,
                "reason": f"Semgrep taint model compilation failed: {exc}",
                "findings": [],
            }
    custom_rules_config = custom_rules_dir.with_suffix(".yaml") if has_custom_rules else None
    cache_plan = _prepare_semgrep_cache(repo_path, binary) if has_custom_rules else None
    registry_fallback_reason = None
    if cache_plan and cache_plan["incremental"]:
        cache_plan["custom_rules_config"] = custom_rules_config
        active_configs = ["auto", str(custom_rules_config)]
        payload, error = _run_incremental_semgrep(binary, repo_path, timeout, cache_plan)
    else:
        configs = ["auto", str(custom_rules_config)] if has_custom_rules else ["auto"]
        active_configs = configs
        payload, error = _run_semgrep_payload(binary, configs, [str(repo_path)], repo_path, timeout)
    if error and has_custom_rules:
        # Registry rules require Semgrep's remote auto-config. In offline or
        # restricted environments that can fail before the local catalog is
        # scanned; keep Aletheore's deterministic rules available and report
        # the lost registry coverage explicitly instead of dropping every
        # Semgrep result.
        registry_error = error
        active_configs = [str(custom_rules_config)]
        local_payload, local_error = _run_semgrep_payload(
            binary, [str(custom_rules_config)], [str(repo_path)], repo_path, timeout
        )
        if local_payload is not None and not local_error:
            payload = local_payload
            error = None
            registry_fallback_reason = (
                f"registry rules unavailable; local catalog completed: {registry_error}"
            )
    if error:
        return {
            "checked": False,
            "reason": error,
            "findings": [],
        }
    if payload is None:
        return {"checked": False, "reason": "semgrep produced no result payload", "findings": []}

    if has_custom_rules and custom_rules_config:
        payload = _retry_local_fixpoint_timeout_files(
            binary, custom_rules_config, repo_path, timeout, payload, custom_rule_ids,
        )

    normalized_retry_reason = None
    if has_custom_rules and custom_rules_config:
        payload, normalized_retry_reason = _retry_normalized_javascript_partials(
            binary, active_configs, repo_path, timeout, payload,
        )

    if cache_plan is not None and has_custom_rules:
        _cache_custom_results(repo_path, cache_plan, payload, custom_rule_ids)

    test_directory_error = None
    if has_custom_rules and _TEST_DIRECTORY_HINT_RULE in custom_rule_ids:
        test_payload, test_directory_error = _run_test_directory_hint_scan(binary, repo_path, timeout)
        if test_payload is not None:
            payload["results"].extend(test_payload.get("results") or [])
            payload["errors"].extend(test_payload.get("errors") or [])

    payload["results"] = _filter_proven_dead_java_findings(payload.get("results") or [], repo_path)
    payload["results"] = _filter_proven_python_path_containment_findings(payload.get("results") or [], repo_path)
    payload["results"] = _filter_proven_java_crypto_config_findings(payload.get("results") or [], repo_path)
    from aletheore.static_analysis.java_recursion_filter import filter_proven_java_overload_recursion

    payload["results"] = filter_proven_java_overload_recursion(payload.get("results") or [], repo_path)
    from aletheore.static_analysis.swift_recursion_filter import filter_proven_swift_overload_recursion

    payload["results"] = filter_proven_swift_overload_recursion(payload.get("results") or [], repo_path)
    from aletheore.static_analysis.kotlin_recursion_filter import filter_proven_kotlin_overload_recursion

    payload["results"] = filter_proven_kotlin_overload_recursion(payload.get("results") or [], repo_path)
    from aletheore.static_analysis.go_ssrf_filter import filter_go_ssrf_non_http_get_findings

    payload["results"] = filter_go_ssrf_non_http_get_findings(payload.get("results") or [], repo_path)

    # Graph findings carry a cross-file source-to-sink proof. Apply local
    # dead-input filtering to Semgrep's candidates first, then add graph hits
    # so the weaker single-file proof cannot discard the stronger graph result.
    if "java-xss-taint" in custom_rule_ids and _repo_has_java_files(repo_path):
        try:
            from aletheore.static_analysis.java_graph_taint import java_graph_xss_findings

            existing_java_xss = {
                (
                    _relative_path(str(item.get("path") or ""), repo_path),
                    (item.get("start") or {}).get("line"),
                )
                for item in payload.get("results") or []
                if isinstance(item, dict)
                and str(item.get("check_id") or "").rsplit(".", 1)[-1] == "java-xss-taint"
            }
            payload.setdefault("results", []).extend(
                item for item in java_graph_xss_findings(repo_path)
                if (_relative_path(item["path"], repo_path), item["start"]["line"]) not in existing_java_xss
            )
        except Exception:  # noqa: BLE001 - graph enrichment cannot fail the Semgrep scan
            logger.debug("Java call-graph XSS enrichment skipped", exc_info=True)

    if _repo_has_java_files(repo_path):
        try:
            from aletheore.static_analysis.java_graph_taint import java_raw_html_printer_findings

            existing_raw_printer = {
                (
                    _relative_path(str(item.get("path") or ""), repo_path),
                    (item.get("start") or {}).get("line"),
                )
                for item in payload.get("results") or []
                if isinstance(item, dict)
                and str(item.get("check_id") or "").rsplit(".", 1)[-1] == "java-raw-html-printer-parameter"
            }
            payload.setdefault("results", []).extend(
                item for item in java_raw_html_printer_findings(repo_path)
                if (_relative_path(item["path"], repo_path), item["start"]["line"]) not in existing_raw_printer
            )
        except Exception:  # noqa: BLE001 - a native Java AST candidate cannot fail the Semgrep scan
            logger.debug("Java raw HTML printer scan skipped", exc_info=True)

    if not isinstance(payload, dict):
        return {
            "checked": False,
            "reason": f"semgrep produced a non-object report: {type(payload).__name__}",
            "findings": [],
        }

    raw_results = payload.get("results")
    if raw_results is None:
        raw_results = []
    if not isinstance(raw_results, list):
        return {"checked": False, "reason": "semgrep produced a report whose result list is not a list", "findings": []}

    custom_rule_ids = _custom_rule_ids()
    findings = []
    inline_test_spans_by_path: dict[str, list[tuple[int, int]]] = {}
    # Semgrep can report one sink from both the registry and a local rule.
    # Collapse only findings with the same path, line, CWE/category and
    # overlapping source spans; line-only merging would hide distinct sinks
    # written on the same line.
    finding_spans: dict[tuple[str, tuple[str, ...], str, int], list[tuple[int, int, int]]] = {}
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        # `or {}`, not a bare .get(key, {}) default: semgrep can emit an
        # explicit `null` for a present key (not just omit it), and dict.get's
        # default only ever applies when the key is absent - a real bug found
        # via audit (2026-09-21), confirmed to raise AttributeError uncaught
        # (item.get("extra", {}) returns None when "extra" is present as
        # null, and None.get(...) then fails) with no guard anywhere between
        # here and check_static_analysis's per-scanner loop, aborting the
        # whole static-analysis pass on one malformed finding instead of
        # just that finding.
        extra = item.get("extra") or {}
        severity = extra.get("severity", "INFO")
        metadata = extra.get("metadata") or {}
        category = metadata.get("category", "")
        normalized_rule_id = _clean_rule_id(item.get("check_id", ""), custom_rule_ids)
        relative_path = _relative_path(item.get("path", ""), repo_path)
        line = (item.get("start") or {}).get("line", 0)
        finding = {
            "tool": "aletheore_graph" if normalized_rule_id in _NATIVE_GRAPH_RULE_IDS else "semgrep",
            "rule_id": normalized_rule_id,
            "severity": _SEVERITY_MAP.get(severity, "minor"),
            "type": _CATEGORY_TYPE_MAP.get(category, "bug"),
            "path": relative_path,
            "line": line,
            "message": (extra.get("message") or "").strip(),
        }
        start_column = (item.get("start") or {}).get("col")
        if type(start_column) is int and start_column > 0:
            finding["column"] = start_column
        rule_evidence = custom_rule_metadata.get(normalized_rule_id, {}).get("evidence_type")
        if not rule_evidence and normalized_rule_id in _NATIVE_GRAPH_RULE_IDS:
            rule_evidence = metadata.get("evidence_type")
        if rule_evidence:
            finding["evidence_type"] = rule_evidence
        if custom_rule_metadata.get(normalized_rule_id, {}).get("request_input_flow"):
            finding["request_input_flow"] = True
        normalized_category = str(category).strip().lower()
        if normalized_category:
            finding["category"] = (
                normalized_category if normalized_category in _CATEGORY_COUNT_BUCKETS else "other"
            )
        cwe_ids = _normalize_cwe(metadata.get("cwe"))
        if cwe_ids:
            finding["cwe"] = cwe_ids
        # Custom rules carry concise, reviewable fix guidance and a bug-class
        # reference in metadata. Keep these structured for downstream clients
        # (AIR/MCP/PR annotations) instead of making consumers scrape prose.
        fix = metadata.get("fix")
        if isinstance(fix, str) and fix.strip():
            finding["fix"] = fix.strip()
        references = metadata.get("references")
        if isinstance(references, str):
            references = [references]
        if isinstance(references, list):
            normalized_references = [
                reference.strip()
                for reference in references
                if isinstance(reference, str) and reference.strip().startswith(("https://", "http://"))
            ]
            if normalized_references:
                finding["references"] = normalized_references
        # The backlog's promotion gate requires a reviewed sample of at least
        # 50 public-repository hits with >=80% precision. Unmeasured rules
        # remain available in the detailed view as review hints until that
        # evidence is recorded in the rule metadata. Registry rules keep their
        # upstream behavior; this conservative gate applies only to our rules.
        precision = metadata.get("precision_validation") or {}
        precision_samples = precision.get("sample_size", 0) if isinstance(precision, dict) else 0
        precision_rate = precision.get("precision", 0) if isinstance(precision, dict) else 0
        precision_validated = (
            normalized_rule_id not in custom_rule_ids
            or (type(precision_samples) is int and precision_samples >= 50
                and type(precision_rate) in (int, float) and precision_rate >= 0.8)
        )
        confidence = metadata.get("confidence")
        if isinstance(confidence, str) and confidence.strip().upper() in {"HIGH", "MEDIUM", "LOW"}:
            finding["confidence"] = confidence.strip().upper()
        if (metadata.get("hint") is True or not precision_validated
                or finding.get("confidence") == "LOW"):
            finding["hint"] = True
        if _is_test_source(relative_path):
            is_test_code = True
        else:
            if relative_path not in inline_test_spans_by_path:
                inline_test_spans_by_path[relative_path] = _inline_test_spans(repo_path, relative_path)
            is_test_code = any(
                start_line <= line <= end_line
                for start_line, end_line in inline_test_spans_by_path[relative_path]
            )
        if is_test_code:
            # Test code is useful context, but a hit there does not establish
            # that production callers can reach the same operation. Keep the
            # evidence visible while collapsing it with other review hints.
            finding["test_code"] = True
            finding["hint"] = True
        start = item.get("start") or {}
        end = item.get("end") or {}
        start_offset = start.get("offset")
        end_offset = end.get("offset")
        dedup_key = None
        if (cwe_ids and type(start_offset) is int and type(end_offset) is int
                and end_offset > start_offset):
            dedup_key = (
                relative_path,
                tuple(cwe_ids),
                normalized_category,
                int(start.get("line", 0)),
            )
        duplicate_index = None
        if dedup_key is not None:
            for previous_start, previous_end, previous_index in finding_spans.get(dedup_key, []):
                if start_offset < previous_end and previous_start < end_offset:
                    duplicate_index = previous_index
                    break
        if duplicate_index is None:
            findings.append(finding)
            if dedup_key is not None:
                finding_spans.setdefault(dedup_key, []).append(
                    (start_offset, end_offset, len(findings) - 1)
                )
            continue

        previous = findings[duplicate_index]
        rule_ids = {previous["rule_id"], *previous.get("also_matched_by", [])}
        rule_ids.add(normalized_rule_id)
        severity_rank = {"critical": 4, "major": 3, "minor": 2, "info": 1}
        if severity_rank.get(finding["severity"], 0) > severity_rank.get(previous["severity"], 0):
            primary = finding
        else:
            primary = previous
        primary["also_matched_by"] = sorted(rule_ids - {primary["rule_id"]})
        findings[duplicate_index] = primary

    jwt_comment_scan = None
    if "jwt-inline-claims-missing-expiry-hint" in custom_rule_ids:
        try:
            from aletheore.static_analysis.jwt_expiry_scanner import check_jwt_expiry_comments

            jwt_scanned_paths = (payload.get("paths") or {}).get("scanned")
            if cache_plan and isinstance(cache_plan.get("jobs"), list):
                # Incremental Semgrep scans only changed custom-rule targets.
                # The native supplement must still consult every current source
                # file so cached comment-hidden findings remain visible.
                jwt_scanned_paths = [str(path) for path, _relative in cache_plan["jobs"]]
            jwt_comment_scan = check_jwt_expiry_comments(
                repo_path,
                jwt_scanned_paths,
            )
            existing_jwt = {
                (item.get("path"), item.get("line"))
                for item in findings
                if item.get("rule_id") == "jwt-inline-claims-missing-expiry-hint"
            }
            for item in jwt_comment_scan.get("findings", []):
                identity = (item.get("path"), item.get("line"))
                if identity in existing_jwt:
                    continue
                existing_jwt.add(identity)
                findings.append(item)
        except Exception:  # noqa: BLE001 - optional AST enrichment must not fail Semgrep
            logger.debug("JWT expiry comment enrichment skipped", exc_info=True)

    # Semgrep emits partial parse and per-rule timeout details in JSON while
    # still returning a successful scan status. Preserve those omissions in
    # the scanner summary so downstream coverage checks never call a partial
    # run clean. Include rule and file for timeouts; cap display volume while
    # retaining an overflow count for very large repositories.
    skipped: list[str] = []
    if isinstance(jwt_comment_scan, dict):
        skipped.extend(
            reason for reason in jwt_comment_scan.get("tools_skipped", [])
            if isinstance(reason, str) and reason
        )
    if registry_fallback_reason:
        skipped.append(registry_fallback_reason)
    if normalized_retry_reason:
        skipped.append(normalized_retry_reason)
    if test_directory_error:
        skipped.append(f"test-directory hint scan skipped: {test_directory_error}")
    errors = payload.get("errors") or []
    for error in errors:
        if not isinstance(error, dict):
            continue
        error_type = error.get("type")
        if isinstance(error_type, list) and error_type:
            error_type = error_type[0]
        error_type = str(error_type or "scan error")
        path = error.get("path")
        relative = _relative_path(path, repo_path) if isinstance(path, str) and path else None
        message = str(error.get("message") or "").splitlines()[0][:240]
        if error_type.lower() == "timeout":
            rule_id = _clean_rule_id(str(error.get("rule_id") or "unknown rule"), custom_rule_ids)
            location = f" on {relative}" if relative else ""
            skipped.append(f"rule {rule_id} timed out{location}: {message}".rstrip(": "))
        else:
            location = f" at {relative}" if relative else ""
            skipped.append(f"{error_type}{location}: {message}".rstrip(": "))
    tools_skipped = skipped[:100]
    if len(skipped) > len(tools_skipped):
        tools_skipped.append(f"{len(skipped) - len(tools_skipped)} additional Semgrep rule/file errors omitted")

    return {
        "checked": True,
        "reason": None,
        "findings": filter_findings(findings, repo_path),
        "tools_skipped": tools_skipped,
    }
