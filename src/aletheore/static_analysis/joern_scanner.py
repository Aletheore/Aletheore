import json
import os
import shutil
# Joern's parser processes repository source as data. Every invocation below
# uses an absolute tool path, a fixed argv list, no shell, and a scan timeout.
import subprocess  # nosec B404
import tempfile
from pathlib import Path

from aletheore.static_analysis._exclusions import excluded_dir_names, filter_findings, has_real_file

# Real cost profile, measured live tonight, is why this is opt-in like
# Bearer (see static_analysis/__init__.py): a CPG build is JVM startup
# plus real parsing work, not a fast stateless subprocess call - building
# a CPG for a single mid-sized real Go package took several real seconds,
# before the query itself even runs. Currently implements exactly one
# custom CFG-based query (asymmetric-cache-trust-go), the Joern sibling of
# semantic_checks.py's _asymmetric_cache_trust_findings_go - see
# docs/audits/deterministic_scanner_evaluation.md for why this exists and
# joern_queries/asymmetric_cache_trust_go.sc for the real, live-validated
# query itself (fires exactly on grafana/grafana#103633's Service.Check,
# zero false positives across three other real Go repos in the same
# corpus).
DEFAULT_JOERN_TIMEOUT_SECONDS = 300
_QUERY_SCRIPT = Path(__file__).parent / "joern_queries" / "asymmetric_cache_trust_go.sc"
_TAINT_SCRIPT = Path(__file__).parent / "joern_queries" / "go_taint_paths.sc"
_JOERN_SOURCE_GLOBS = {
    "C": ("*.c",),
    "C++": ("*.cc", "*.cpp", "*.cxx", "*.h", "*.hh", "*.hpp", "*.hxx"),
    "C#": ("*.cs",),
    "Go": ("*.go",),
    "Java": ("*.java",),
    "JavaScript/TypeScript": ("*.js", "*.jsx", "*.mjs", "*.cjs", "*.ts", "*.tsx", "*.mts", "*.cts"),
    "Kotlin": ("*.kt", "*.kts"),
    "PHP": ("*.php",),
    "Python": ("*.py",),
    "Ruby": ("*.rb",),
    "Rust": ("*.rs",),
    "Swift": ("*.swift",),
}


def _store_dataflow_paths(repo_path: Path, paths: list[dict]) -> None:
    """Keep native paths in the same local evidence store as imported SARIF."""
    from aletheore.dataflow_evidence import DataflowError, FILE_NAME, SCHEMA_VERSION, load_dataflow

    try:
        data = load_dataflow(repo_path)
    except DataflowError:
        return  # leave a file this version cannot read as it is, rather than replace what was imported into it
    retained = [item for item in (data.get("paths") or []) if isinstance(item, dict) and item.get("tool") != "joern"]
    target = repo_path / ".aletheore" / FILE_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    document = {
        **data,
        "schema_version": SCHEMA_VERSION,
        "format": "Aletheore static data-flow evidence",
        "paths": retained + paths,
        "coverage": {
            **(data.get("coverage") or {}),
            "joern_paths_imported": len(paths),
            "joern_scope": "Go HTTP-to-command and net/http URL; JavaScript/TypeScript request-to-filesystem paths, shell and HTTP-client URLs; Java servlet request-to-filesystem paths, URL construction, Spring RestTemplate URLs, SQL and process execution; PHP request-to-cURL/Guzzle URLs and shell functions; Ruby request-to-Net::HTTP/URI URLs and Kernel/IO shell functions; C/C++ request-to-libcurl URLs and system/popen; Swift Vapor request-to-URLSession URLs and Darwin/Glibc shell functions; C# request-to-HttpClient URLs and Process.Start arguments; Kotlin Ktor request-to-HttpClient URLs and Runtime.exec/ProcessBuilder; Rust request-to-reqwest URLs and process executable selection; Python request-to-file paths, HTTP-client URLs, shell and SQL; and C/C++/C#/Python/Java/JavaScript/TypeScript/Kotlin/PHP/Ruby/Rust/Swift request-to-SQL graph-reachable candidate flows",
        },
    }
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(target)


def check_joern(repo_path: Path, timeout: int = DEFAULT_JOERN_TIMEOUT_SECONDS) -> dict:
    """Run every available Joern language adapter present in the repository."""
    present = [
        language
        for language, patterns in _JOERN_SOURCE_GLOBS.items()
        if any(has_real_file(repo_path, pattern) for pattern in patterns)
    ]
    if not present:
        return {"checked": True, "reason": None, "findings": [], "not_applicable": "no Joern-supported source files"}

    adapters = {
        "Python": _check_joern_python,
        "Java": _check_joern_java,
        "JavaScript/TypeScript": _check_joern_javascript,
        "C#": _check_joern_csharp,
        "Rust": _check_joern_rust,
        "Swift": _check_joern_swift,
        "Kotlin": _check_joern_kotlin,
        "PHP": _check_joern_php,
        "Ruby": _check_joern_ruby,
    }
    results: list[tuple[list[str], dict]] = []
    c_family = [language for language in ("C", "C++") if language in present]
    if c_family:
        results.append((c_family, _check_joern_c_cpp(repo_path, timeout)))
    if "Go" in present:
        results.append((["Go"], _check_joern_go(repo_path, timeout)))
    for language in ("Python", "Java", "JavaScript/TypeScript", "C#", "Kotlin", "PHP", "Ruby", "Rust", "Swift"):
        if language in present:
            results.append(([language], adapters[language](repo_path, timeout)))

    if present == ["Go"] and results and results[0][1].get("checked") is False:
        # Preserve the established single-language Go error shape for callers
        # that surface scanner setup failures directly.
        return results[0][1]

    analyzed = [language for languages, result in results if result.get("checked") is True for language in languages]
    skipped = [language for language in present if language not in analyzed]
    unsupported = [language for language in present if language not in adapters and language not in {"Go", "C", "C++"}]
    paths = [path for _languages, result in results for path in result.get("dataflow_paths", [])]
    findings = [finding for _languages, result in results for finding in result.get("findings", [])]
    reasons = [str(result["reason"]) for _languages, result in results if result.get("reason")]
    if unsupported:
        reasons.append(
            "cross-file Joern taint is not implemented for " + ", ".join(unsupported)
            + "; those languages were detected but not analyzed"
        )
    if paths:
        _store_dataflow_paths(repo_path, paths)
    return {
        "checked": not skipped,
        "reason": "; ".join(reasons) or None,
        "findings": findings,
        "dataflow_paths": paths,
        "analyzed_languages": analyzed,
        "skipped_languages": skipped,
    }


def _check_joern_go(repo_path: Path, timeout: int) -> dict:
    if not has_real_file(repo_path, "*.go"):
        return {"checked": True, "reason": None, "findings": [], "dataflow_paths": []}

    gosrc2cpg = shutil.which("gosrc2cpg")
    joern = shutil.which("joern")
    if gosrc2cpg is None or joern is None:
        return {"checked": False, "reason": "joern not installed", "findings": []}
    # Resolve to absolute paths before the subprocess calls below switch
    # their cwd to a throwaway tmp_path - shutil.which() can return a path
    # relative to a relative PATH entry, which a scanned (untrusted) repo
    # could otherwise shadow with its own same-named executable, the same
    # class the other 7 scanner wrappers in this package were already
    # fixed for (Strix security review, 2026-10-15). This one was missed
    # then: cwd here is a fresh empty tempdir rather than repo_path, which
    # accidentally narrows the window (a relative result would fail to
    # resolve rather than silently run an attacker binary) but is fragile
    # to rely on - resolving explicitly is the same real fix regardless.
    gosrc2cpg = os.path.abspath(gosrc2cpg)
    joern = os.path.abspath(joern)

    # Real requirement confirmed live: gosrc2cpg needs a go.mod at (or
    # above) the parse target to resolve module context - pointing it at a
    # bare subdirectory with no go.mod of its own fails immediately.
    if not (repo_path / "go.mod").exists():
        return {
            "checked": False,
            "reason": "joern requires a go.mod at the scanned root (Go module context)",
            "findings": [],
        }

    # Real gap found via audit: unlike every sibling scanner here (bandit,
    # bearer, gosec, pmd, semgrep, sonarqube all join a flag and its value
    # into one `--flag=value`/comma-joined argv token), this appends
    # `name` as its OWN separate argv element after `--exclude` - and
    # `name` can be an arbitrary slash-free string from a scanned repo's
    # own .aletheore.json (fully attacker-controlled when scanning a
    # third-party repo, see excluded_dir_names/repo_config.py). A
    # dash-prefixed value would reach gosrc2cpg's own argument parser
    # looking like a new flag rather than --exclude's value - skipping
    # such entries here costs nothing: filter_findings below is still the
    # authoritative backstop for anything a native --exclude flag misses.
    exclude_args = []
    for name in excluded_dir_names(repo_path):
        if name.startswith("-"):
            continue
        exclude_args.extend(["--exclude", name])

    # Real bug found live building this: running `joern`/`gosrc2cpg` with
    # cwd left at its default writes a `workspace/<project>/` directory
    # wherever the calling process happened to be running from - including,
    # confirmed directly, this repo's own root. Both steps below run with
    # an explicit throwaway tmp_path as cwd so nothing ever lands in
    # repo_path or the caller's own working directory.
    with tempfile.TemporaryDirectory(prefix="aletheore-joern-") as tmp:
        tmp_path = Path(tmp)
        cpg_path = tmp_path / "cpg.bin"
        output_path = tmp_path / "findings.json"
        taint_output_path = tmp_path / "taint-paths.json"

        try:
            build_result = subprocess.run(  # nosec B603
                [gosrc2cpg, str(repo_path), "-o", str(cpg_path), *exclude_args],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"joern CPG build timed out after {timeout}s", "findings": []}
        except OSError as exc:
            return {"checked": False, "reason": f"joern CPG build failed to run: {exc}", "findings": []}

        if build_result.returncode != 0 or not cpg_path.exists():
            return {
                "checked": False,
                "reason": f"joern CPG build failed: {(build_result.stderr or build_result.stdout)[-500:]}",
                "findings": [],
            }

        try:
            query_result = subprocess.run(  # nosec B603
                [
                    joern, "--script", str(_QUERY_SCRIPT),
                    "--param", f"cpgPath={cpg_path}",
                    "--param", f"outputPath={output_path}",
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"joern query timed out after {timeout}s", "findings": []}
        except OSError as exc:
            return {"checked": False, "reason": f"joern query failed to run: {exc}", "findings": []}

        if not output_path.exists():
            return {
                "checked": False,
                "reason": f"joern query produced no output: {(query_result.stderr or query_result.stdout)[-500:]}",
                "findings": [],
            }

        try:
            findings = json.loads(output_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"checked": False, "reason": "joern query produced unparseable output", "findings": []}
        if not isinstance(findings, list):
            return {"checked": False, "reason": "joern query produced non-list output", "findings": []}
        findings = [item for item in findings if isinstance(item, dict)]

        try:
            taint_result = subprocess.run(  # nosec B603 - fixed argv built by Aletheore, no shell
                [joern, "--script", str(_TAINT_SCRIPT), "--param", f"cpgPath={cpg_path}",
                 "--param", f"outputPath={taint_output_path}"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"joern data-flow query timed out after {timeout}s", "findings": []}
        except OSError as exc:
            return {"checked": False, "reason": f"joern data-flow query failed to run: {exc}", "findings": []}
        if taint_result.returncode != 0 or not taint_output_path.exists():
            return {"checked": False, "reason": f"joern data-flow query failed: {(taint_result.stderr or taint_result.stdout)[-500:]}", "findings": []}
        try:
            raw_paths = json.loads(taint_output_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"checked": False, "reason": "joern data-flow query produced unparseable output", "findings": []}
        dataflow_paths = []
        if isinstance(raw_paths, list):
            for row in raw_paths[:500]:
                if not isinstance(row, dict) or not isinstance(row.get("nodes"), list) or len(row["nodes"]) < 2:
                    continue
                normalized = []
                for node in row["nodes"]:
                    if not isinstance(node, dict) or not isinstance(node.get("file"), str):
                        continue
                    source_file = Path(node["file"])
                    if not source_file.is_absolute():
                        source_file = repo_path / source_file
                    try:
                        relative = source_file.resolve().relative_to(repo_path.resolve()).as_posix()
                    except (ValueError, OSError):
                        continue
                    location = {"file": relative, "message": str(node.get("code", ""))[:1000]}
                    if isinstance(node.get("line"), int) and node["line"] > 0:
                        location["line"] = node["line"]
                    normalized.append(location)
                if len(normalized) >= 2:
                    category = row.get("category", "go-http-command-flow")
                    is_ssrf = category == "go-http-input-to-ssrf-url"
                    candidate = {
                        "tool": "joern", "rule_id": category,
                        "rule_name": "HTTP input reaches a Go HTTP client URL" if is_ssrf else "HTTP input reaches command execution",
                        "level": "warning",
                        "message": (
                            "A source-to-sink data-flow path connects an HTTP input to a Go HTTP client URL."
                            if is_ssrf else "A source-to-sink data-flow path connects an HTTP input to command execution."
                        ),
                        **({"cwe": "CWE-918"} if is_ssrf else {}),
                        "source": normalized[0], "hops": normalized[1:-1], "sink": normalized[-1],
                        "confidence": "matched", "evidence_type": "static",
                    }
                    locations = [candidate["source"], *candidate["hops"], candidate["sink"]]
                    safe_paths = filter_findings([{"path": location["file"]} for location in locations], repo_path)
                    if len(safe_paths) == len(locations):
                        dataflow_paths.append(candidate)

    # Real bug found via audit (2026-09-21): every other scanner in this
    # package (bandit, bearer, gosec, semgrep, sonarqube) ends its return
    # with filter_findings(findings, repo_path) - the "authoritative
    # correctness backstop, independent of whether a given tool's own
    # native exclude flag actually honored excluded_dir_names" (see that
    # function's own docstring). check_joern above DOES pass exclude_args
    # to gosrc2cpg at CPG-build time (a native exclusion attempt, same as
    # the other tools' own flags), but never applied this same backstop -
    # a finding under .worktrees/, .repowise/, or a user's ignored_paths
    # could reach the caller unfiltered if that native exclusion didn't
    # hold, exactly the gap filter_findings exists to close for every
    # other scanner here.
    findings = filter_findings(findings, repo_path)
    return {"checked": True, "reason": None, "findings": findings, "dataflow_paths": dataflow_paths}


def _check_joern_python(repo_path: Path, timeout: int) -> dict:
    """Run bounded Python CPG flows to SQL, command, URL, and file sinks."""
    joern_parse = shutil.which("joern-parse")
    joern_export = shutil.which("joern-export")
    if joern_parse is None or joern_export is None:
        return {"checked": False, "reason": "joern-parse and joern-export are required for Python cross-file taint", "findings": [], "skipped_languages": ["Python"]}
    joern_parse, joern_export = os.path.abspath(joern_parse), os.path.abspath(joern_export)
    from aletheore.static_analysis.joern_crossfile_taint import CPGExportLimitExceeded, extract_python_request_flows

    with tempfile.TemporaryDirectory(prefix="aletheore-joern-python-") as tmp:
        tmp_path = Path(tmp)
        cpg_path, export_path = tmp_path / "cpg.bin", tmp_path / "export"
        try:
            parsed = subprocess.run(  # nosec B603
                [joern_parse, str(repo_path), "--language", "pythonsrc", "-o", str(cpg_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
            if parsed.returncode != 0 or not cpg_path.is_file():
                return {"checked": False, "reason": f"joern Python CPG build failed: {(parsed.stderr or parsed.stdout)[-500:]}", "findings": [], "skipped_languages": ["Python"]}
            exported = subprocess.run(  # nosec B603
                [joern_export, "--repr", "cpg", "--format", "neo4jcsv", "-o", str(export_path), str(cpg_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
            if exported.returncode != 0 or not export_path.is_dir():
                return {"checked": False, "reason": f"joern Python CPG export failed: {(exported.stderr or exported.stdout)[-500:]}", "findings": [], "skipped_languages": ["Python"]}
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"joern Python CPG build/export timed out after {timeout}s", "findings": [], "skipped_languages": ["Python"]}
        except OSError as exc:
            return {"checked": False, "reason": f"joern Python CPG build/export failed to run: {exc}", "findings": [], "skipped_languages": ["Python"]}
        try:
            paths = extract_python_request_flows(export_path, repo_path)
        except CPGExportLimitExceeded as exc:
            return {"checked": False, "reason": f"joern Python flow extraction skipped: {exc}", "findings": [], "skipped_languages": ["Python"]}

    paths = [path for path in paths if len(filter_findings([{"path": location["file"]} for location in [path["source"], *path["hops"], path["sink"]]], repo_path)) == len(path["hops"]) + 2]
    findings = [{
        "tool": "joern", "rule_id": path["rule_id"], "rule_name": path["rule_name"],
        "severity": "minor", "type": "vulnerability", "category": "security",
        "cwe": [path.get("cwe", "CWE-89")],
        "confidence": "LOW", "hint": True, "evidence_type": "cross_file_candidate",
        "request_input_flow": True, "flow_source": path["source"], "flow_hops": path["hops"],
        "path": path["sink"]["file"], "line": path["sink"].get("line"),
        **({"column": path["sink"]["column"]} if isinstance(path["sink"].get("column"), int) else {}),
        "message": path["message"],
    } for path in paths]
    return {"checked": True, "reason": None, "findings": findings, "dataflow_paths": paths, "analyzed_languages": ["Python"], "skipped_languages": []}


def _check_joern_java(repo_path: Path, timeout: int) -> dict:
    """Run Java CPG export and expose cross-file SQL, command, and URL paths as hints."""
    joern_parse = shutil.which("joern-parse")
    joern_export = shutil.which("joern-export")
    if joern_parse is None or joern_export is None:
        return {"checked": False, "reason": "joern-parse and joern-export are required for Java cross-file taint", "findings": [], "skipped_languages": ["Java"]}
    joern_parse, joern_export = os.path.abspath(joern_parse), os.path.abspath(joern_export)
    from aletheore.static_analysis.joern_crossfile_taint import CPGExportLimitExceeded, extract_java_request_sql_flows

    with tempfile.TemporaryDirectory(prefix="aletheore-joern-java-") as tmp:
        tmp_path = Path(tmp)
        cpg_path, export_path = tmp_path / "cpg.bin", tmp_path / "export"
        try:
            parsed = subprocess.run(  # nosec B603
                [joern_parse, str(repo_path), "--language", "javasrc", "-o", str(cpg_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
            if parsed.returncode != 0 or not cpg_path.is_file():
                return {"checked": False, "reason": f"joern Java CPG build failed: {(parsed.stderr or parsed.stdout)[-500:]}", "findings": [], "skipped_languages": ["Java"]}
            exported = subprocess.run(  # nosec B603
                [joern_export, "--repr", "cpg", "--format", "neo4jcsv", "-o", str(export_path), str(cpg_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
            if exported.returncode != 0 or not export_path.is_dir():
                return {"checked": False, "reason": f"joern Java CPG export failed: {(exported.stderr or exported.stdout)[-500:]}", "findings": [], "skipped_languages": ["Java"]}
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"joern Java CPG build/export timed out after {timeout}s", "findings": [], "skipped_languages": ["Java"]}
        except OSError as exc:
            return {"checked": False, "reason": f"joern Java CPG build/export failed to run: {exc}", "findings": [], "skipped_languages": ["Java"]}
        try:
            paths = extract_java_request_sql_flows(export_path, repo_path)
        except CPGExportLimitExceeded as exc:
            return {"checked": False, "reason": f"joern Java flow extraction skipped: {exc}", "findings": [], "skipped_languages": ["Java"]}

    paths = [path for path in paths if len(filter_findings([{"path": location["file"]} for location in [path["source"], *path["hops"], path["sink"]]], repo_path)) == len(path["hops"]) + 2]
    findings = [{
        "tool": "joern", "rule_id": path["rule_id"], "rule_name": path["rule_name"],
        "severity": "minor", "type": "vulnerability", "category": "security",
        "cwe": [path.get("cwe", "CWE-89")],
        "confidence": "LOW", "hint": True, "evidence_type": "cross_file_candidate",
        "request_input_flow": True, "flow_source": path["source"], "flow_hops": path["hops"],
        "path": path["sink"]["file"], "line": path["sink"].get("line"),
        **({"column": path["sink"]["column"]} if isinstance(path["sink"].get("column"), int) else {}),
        "message": path["message"],
    } for path in paths]
    return {"checked": True, "reason": None, "findings": findings, "dataflow_paths": paths, "analyzed_languages": ["Java"], "skipped_languages": []}


def _check_joern_javascript(repo_path: Path, timeout: int) -> dict:
    """Run JavaScript/TypeScript CPG export and expose request-to-SQL hints."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_javascript_request_sql_flows

    return _check_joern_export(
        repo_path,
        timeout,
        language="JavaScript/TypeScript",
        frontend="jssrc",
        extractor=extract_javascript_request_sql_flows,
        tool_label="JavaScript/TypeScript",
    )


def _check_joern_ruby(repo_path: Path, timeout: int) -> dict:
    """Run Ruby CPG export and expose Rails/Sinatra SQL and shell hints."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_ruby_request_sql_flows

    return _check_joern_export(
        repo_path,
        timeout,
        language="Ruby",
        frontend="rubysrc",
        extractor=extract_ruby_request_sql_flows,
        tool_label="Ruby",
    )


def _check_joern_kotlin(repo_path: Path, timeout: int) -> dict:
    """Run Kotlin CPG export and expose Ktor request-to-SQL/command/URL hints."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_kotlin_request_sql_flows

    return _check_joern_export(
        repo_path,
        timeout,
        language="Kotlin",
        frontend="kotlin",
        extractor=extract_kotlin_request_sql_flows,
        tool_label="Kotlin",
    )


def _check_joern_php(repo_path: Path, timeout: int) -> dict:
    """Run PHP CPG export and expose request-to-SQL/command/URL hints."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_php_request_sql_flows

    return _check_joern_export(
        repo_path,
        timeout,
        language="PHP",
        frontend="php",
        extractor=extract_php_request_sql_flows,
        tool_label="PHP",
    )


def _check_joern_c_cpp(repo_path: Path, timeout: int) -> dict:
    """Run Joern's new C frontend for C/C++ SQL and shell flows."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_c_cpp_request_sql_flows

    return _check_joern_export(
        repo_path,
        timeout,
        language="C/C++",
        frontend="newc",
        extractor=extract_c_cpp_request_sql_flows,
        tool_label="C/C++",
    )


def _check_joern_csharp(repo_path: Path, timeout: int) -> dict:
    """Run C# CPG export and expose ASP.NET request-to-SQL/command hints."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_csharp_request_sql_flows

    return _check_joern_export(
        repo_path,
        timeout,
        language="C#",
        frontend="csharpsrc",
        extractor=extract_csharp_request_sql_flows,
        tool_label="C#",
    )


def _check_joern_rust(repo_path: Path, timeout: int) -> dict:
    """Run Rust CPG export and expose request-to-SQL/process candidates."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_rust_request_sql_flows

    return _check_joern_export(repo_path, timeout, language="Rust", frontend="rust", extractor=extract_rust_request_sql_flows, tool_label="Rust")


def _check_joern_swift(repo_path: Path, timeout: int) -> dict:
    """Run Swift CPG export and expose Vapor request-to-SQL/shell candidates."""
    from aletheore.static_analysis.joern_crossfile_taint import extract_swift_request_sql_flows

    return _check_joern_export(repo_path, timeout, language="Swift", frontend="swiftsrc", extractor=extract_swift_request_sql_flows, tool_label="Swift")


def _check_joern_export(repo_path: Path, timeout: int, *, language: str, frontend: str, extractor, tool_label: str) -> dict:
    """Run a bounded Joern frontend/export adapter with one flow extractor."""
    joern_parse = shutil.which("joern-parse")
    joern_export = shutil.which("joern-export")
    if joern_parse is None or joern_export is None:
        return {"checked": False, "reason": f"joern-parse and joern-export are required for {tool_label} cross-file taint", "findings": [], "skipped_languages": [language]}
    joern_parse, joern_export = os.path.abspath(joern_parse), os.path.abspath(joern_export)
    from aletheore.static_analysis.joern_crossfile_taint import CPGExportLimitExceeded

    with tempfile.TemporaryDirectory(prefix=f"aletheore-joern-{tool_label.lower().replace('/', '-')}-") as tmp:
        tmp_path = Path(tmp)
        cpg_path, export_path = tmp_path / "cpg.bin", tmp_path / "export"
        try:
            parsed = subprocess.run(  # nosec B603
                [joern_parse, str(repo_path), "--language", frontend, "-o", str(cpg_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
            if parsed.returncode != 0 or not cpg_path.is_file():
                return {"checked": False, "reason": f"joern {tool_label} CPG build failed: {(parsed.stderr or parsed.stdout)[-500:]}", "findings": [], "skipped_languages": [language]}
            exported = subprocess.run(  # nosec B603
                [joern_export, "--repr", "cpg", "--format", "neo4jcsv", "-o", str(export_path), str(cpg_path)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=tmp_path,
            )
            if exported.returncode != 0 or not export_path.is_dir():
                return {"checked": False, "reason": f"joern {tool_label} CPG export failed: {(exported.stderr or exported.stdout)[-500:]}", "findings": [], "skipped_languages": [language]}
        except subprocess.TimeoutExpired:
            return {"checked": False, "reason": f"joern {tool_label} CPG build/export timed out after {timeout}s", "findings": [], "skipped_languages": [language]}
        except OSError as exc:
            return {"checked": False, "reason": f"joern {tool_label} CPG build/export failed to run: {exc}", "findings": [], "skipped_languages": [language]}
        try:
            paths = extractor(export_path, repo_path)
        except CPGExportLimitExceeded as exc:
            return {"checked": False, "reason": f"joern {tool_label} flow extraction skipped: {exc}", "findings": [], "skipped_languages": [language]}

    paths = [path for path in paths if len(filter_findings([{"path": location["file"]} for location in [path["source"], *path["hops"], path["sink"]]], repo_path)) == len(path["hops"]) + 2]
    findings = [{
        "tool": "joern", "rule_id": path["rule_id"], "rule_name": path["rule_name"],
        "severity": "minor", "type": "vulnerability", "category": "security",
        "cwe": [path.get("cwe", "CWE-89")],
        "confidence": "LOW", "hint": True, "evidence_type": "cross_file_candidate",
        "request_input_flow": True, "flow_source": path["source"], "flow_hops": path["hops"],
        "path": path["sink"]["file"], "line": path["sink"].get("line"),
        **({"column": path["sink"]["column"]} if isinstance(path["sink"].get("column"), int) else {}),
        "message": path["message"],
    } for path in paths]
    return {"checked": True, "reason": None, "findings": findings, "dataflow_paths": paths, "analyzed_languages": [language], "skipped_languages": []}
