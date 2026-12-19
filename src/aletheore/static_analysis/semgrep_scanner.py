import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

import yaml

from aletheore.subprocess_utils import command_argv
from aletheore.static_analysis._exclusions import count_real_files, excluded_dir_names, filter_findings

# Matches the real, live-verified invocation from tonight's evaluation
# (docs/audits/deterministic_scanner_evaluation.md): `--config=auto` pulls
# Semgrep's community registry (1074 rules loaded against a real Go repo,
# no login required for the public ruleset) - confirmed working without any
# API key. Our own custom rules (oauth-state-not-random.yaml and anything
# added alongside it) load from the sibling semgrep_rules/ dir via a second
# --config, which Semgrep merges rather than replaces.
logger = logging.getLogger(__name__)

_CUSTOM_RULES_DIR = Path(__file__).parent / "semgrep_rules"

# Real bug found by an independent benchmark run the same night: a flat
# 180s (this package's original default) was fast enough for this repo's
# own ~3,331-file tree (12.8s, real-measured) but timed out on every real
# full-scan pass against a genuinely monorepo-scale Go repo
# (grafana/grafana) - the same "fast on a moderate repo, not fast on a
# huge one" gap already found and fixed for Bearer. Scaled the same way,
# generously over the one real rate this package has measured (~3.8ms/file
# at 3331 files/12.8s) rather than a tight fit to it - Semgrep is on by
# default (unlike Bearer/Joern), so under-scaling here silently degrades
# every large-repo scan's coverage, not just an opt-in one's.
SEMGREP_BASE_TIMEOUT_SECONDS = 60
SEMGREP_PER_FILE_SECONDS = 0.05
# 30 minutes is a real, meaningful cost for an on-by-default check on a
# large enough repo - flagged in the integration scope doc as worth a
# second look, not silently accepted as fine just because it's bounded.
SEMGREP_MAX_TIMEOUT_SECONDS = 1800
# Semgrep applies this per rule/file pair. Keep its per-file rule timeout
# explicit so a rule that cannot finish is reported as a partial result,
# rather than silently losing coverage behind Semgrep's implicit default.
SEMGREP_RULE_TIMEOUT_SECONDS = 10
SEMGREP_TIMEOUT_THRESHOLD = 3

# Semgrep's own three-level severity (ERROR/WARNING/INFO) has no
# blocker/critical split, so ERROR is mapped to "critical" rather than
# "blocker" - "blocker" is reserved for a tool (SonarQube) that actually
# distinguishes the two. This is the draft severity/type mapping the
# integration scope doc flagged as a real judgment call worth a second
# look, not a settled taxonomy - revisit if it misranks real findings once
# results start flowing through PR review.
_SEVERITY_MAP = {"ERROR": "critical", "WARNING": "major", "INFO": "minor"}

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


def _scaled_timeout(repo_path: Path) -> int:
    file_count = count_real_files(repo_path)
    return min(SEMGREP_MAX_TIMEOUT_SECONDS, int(SEMGREP_BASE_TIMEOUT_SECONDS + file_count * SEMGREP_PER_FILE_SECONDS))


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
    except ValueError:
        return raw_path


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


def _custom_rule_ids() -> set[str]:
    ids: set[str] = set()
    for yaml_file in _CUSTOM_RULES_DIR.glob("*.yaml"):
        try:
            data = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
        except (yaml.YAMLError, OSError):
            continue
        for rule in (data or {}).get("rules", []):
            rule_id = rule.get("id")
            if rule_id:
                ids.add(rule_id)
    return ids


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


_DISABLE_ENV = "ALETHEORE_DISABLE_SEMGREP"
_FALSE_VALUES = {"", "0", "false", "no", "off"}


def _semgrep_disabled() -> bool:
    return os.environ.get(_DISABLE_ENV, "").strip().lower() not in _FALSE_VALUES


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

    if timeout is None:
        timeout = _scaled_timeout(repo_path)

    cmd = [binary, "--config=auto"]
    # Our own rules ship as package data. If the directory is not there (an install that
    # did not package it, which every pip-installed copy was from 2026-09-21 until the
    # package data was fixed), passing it makes semgrep exit 7 ("invalid configuration")
    # and the WHOLE scan fails, registry rules included. Skip only the custom rules.
    if any(_CUSTOM_RULES_DIR.glob("*.yaml")):
        cmd += ["--config", str(_CUSTOM_RULES_DIR)]
    else:
        logger.warning("semgrep custom rules not found at %s; running registry rules only", _CUSTOM_RULES_DIR)
    cmd += [
        "--timeout", str(SEMGREP_RULE_TIMEOUT_SECONDS),
        "--timeout-threshold", str(SEMGREP_TIMEOUT_THRESHOLD),
        "--json", "--quiet", str(repo_path),
    ]
    # Real bug found live wiring this up: passing --metrics=off alongside
    # --config=auto is a hard Semgrep error ("Cannot create auto config
    # when metrics are off"), exit code 2, empty stdout - json.loads("{}")
    # on the empty fallback would have silently reported "checked: True,
    # zero findings" for what was actually a total scan failure. Not
    # passing --metrics=off at all, matching tonight's real, working,
    # live-verified invocation exactly - Semgrep's `auto` registry access
    # is designed around metrics being on, not a knob this wrapper can
    # override.
    for name in excluded_dir_names(repo_path):
        cmd.append(f"--exclude={name}")

    try:
        result = subprocess.run(command_argv(*cmd, cwd=repo_path),  # nosec B603 - absolute tool, validated argv; unsupported batch launchers rejected
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=repo_path)
    except subprocess.TimeoutExpired:
        return {"checked": False, "reason": f"semgrep timed out after {timeout}s", "findings": []}
    except OSError as exc:
        return {"checked": False, "reason": f"semgrep failed to run: {exc}", "findings": []}

    # Semgrep's own exit codes: 0 = clean, 1 = findings present, >=2 = a
    # real failure (bad config, parse error the JSON output never
    # represents). Only 0/1 get treated as "ran successfully" - anything
    # else must surface as checked:False rather than risk parsing
    # leftover/partial stdout as if it were a complete, trustworthy result.
    if result.returncode not in (0, 1):
        return {
            "checked": False,
            "reason": f"semgrep exited {result.returncode}: {(result.stderr or result.stdout)[-500:]}",
            "findings": [],
        }

    # With --json, Semgrep prints a JSON document on every real run (exit 0 or 1). Empty stdout
    # means it never got that far: a crash on import exits 1 with a traceback on stderr, which
    # the exit-code check above reads as "findings present". Treating that as {} reported a
    # clean scan for a scanner that did not run.
    if not result.stdout.strip():
        return {
            "checked": False,
            "reason": f"semgrep exited {result.returncode} without any output: {(result.stderr or '')[-500:]}",
            "findings": [],
        }

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return {
            "checked": False,
            "reason": f"semgrep produced unparseable output: {(result.stderr or '')[:300]}",
            "findings": [],
        }

    custom_rule_ids = _custom_rule_ids()
    findings = []
    for item in payload.get("results", []):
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
        finding = {
            "tool": "semgrep",
            "rule_id": normalized_rule_id,
            "severity": _SEVERITY_MAP.get(severity, "minor"),
            "type": _CATEGORY_TYPE_MAP.get(category, "bug"),
            "path": _relative_path(item.get("path", ""), repo_path),
            "line": (item.get("start") or {}).get("line", 0),
            "message": (extra.get("message") or "").strip(),
        }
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
        findings.append(finding)

    # Semgrep emits partial parse and per-rule timeout details in JSON while
    # still returning a successful scan status. Preserve those omissions in
    # the scanner summary so downstream coverage checks never call a partial
    # run clean. Include rule and file for timeouts; cap display volume while
    # retaining an overflow count for very large repositories.
    skipped: list[str] = []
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
