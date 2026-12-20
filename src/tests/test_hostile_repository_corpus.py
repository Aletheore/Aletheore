"""End-to-end resource-bound gate for hostile repository inputs.

Kept separate from ordinary unit tests because it creates 100,000 files and
runs a complete bounded scan in a child process. The release workflow runs it
before publishing.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import warnings
from pathlib import Path

import pytest


def _write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8", errors="strict")
    else:
        path.write_bytes(content)


def _report_validation_skips(stdout: str) -> int:
    """Turn optional child validators' skip markers into visible pytest warnings."""
    skips = [line for line in stdout.splitlines() if line.startswith("VALIDATION SKIPPED:")]
    for line in skips:
        # Pytest captures stdout from passing tests by default; warnings remain
        # visible in its summary so optional validation gaps are not hidden.
        warnings.warn(line, RuntimeWarning, stacklevel=2)
    return len(skips)


def test_hostile_corpus_reports_optional_validator_skips():
    with pytest.warns(RuntimeWarning, match="VALIDATION SKIPPED: Semgrep is not installed") as emitted:
        count = _report_validation_skips(
            "VALIDATION SKIPPED: Semgrep is not installed; document rule scan skipped\n"
            "ordinary child output\n"
        )
    assert count == 1
    assert len(emitted) == 1
    assert _report_validation_skips("") == 0


def _build_hostile_repo(root: Path) -> None:
    # Parser recursion, huge config, one-line and malformed source inputs.
    nested = "0"
    for _ in range(10_000):
        nested = "[" + nested + "]"
    _write(root / "package-lock.json", '{"lockfileVersion":1,"dependencies":' + nested + "}")
    _write(root / "docker-compose.yml", "services:\n  app:\n    image: app\nextra: " + nested)
    _write(root / "pyproject.toml", "value = " + "[" * 10_000 + "0" + "]" * 10_000)
    _write(root / "package.json", '{"name":"hostile","payload":"' + "x" * 5_000_000 + '"}')

    # An alias graph with exponential expansion if a consumer recursively
    # materializes aliases instead of preserving references or enforcing caps.
    yaml_bomb = 'a0: &a0 ["x"]\n'
    for index in range(1, 21):
        yaml_bomb += f"a{index}: &a{index} [*a{index - 1}, *a{index - 1}]\n"
    _write(root / "yaml-alias-bomb.yml", yaml_bomb)

    # A million-key JSON object is written incrementally so the test builder
    # does not itself need to hold the entire object graph in memory.
    wide = root / "wide.json"
    with wide.open("w", encoding="utf-8") as handle:
        handle.write("{")
        for index in range(1_000_000):
            if index:
                handle.write(",")
            handle.write(f'"k{index}":0')
        handle.write("}")

    _write(root / "src" / "deep.py", "x = " + "(" * 100_000 + "0" + ")" * 100_000)
    _write(root / "src" / "large-line.py", "payload = '" + "x" * 5_000_000 + "'\n")
    _write(root / "src" / "newlines.py", "\n" * 100_000)
    _write(root / "src" / "invalid-utf8.py", b"value = '\xff\x00\xfe'\n")
    _write(root / "src" / "bom.py", b"\xef\xbb\xbfvalue = 1\r\n")
    _write(root / "src" / "crlf.py", b"a = 1\r\nb = 2\r\nc = 3\r\n")
    _write(root / "src" / "mixed-endings.py", b"a = 1\r\nb = 2\nc = 3\r\n")
    _write(root / "src" / "space and \u03b1.py", "value = 1\n")
    _write(root / "src" / "odd\nname.py", "value = 2\n")
    _write(root / "src" / "-leading-dash.py", "value = 4\n")
    _write(root / "src" / "CON.py", "value = 3\n")

    # Deep directory tree, with the total path kept under common OS limits.
    # Use directory-relative syscalls: the final path intentionally exceeds
    # macOS PATH_MAX, while each individual component remains valid.
    deep_fd = os.open(root, os.O_RDONLY)
    try:
        for _ in range(500):
            os.mkdir("d", dir_fd=deep_fd)
            child_fd = os.open("d", os.O_RDONLY, dir_fd=deep_fd)
            os.close(deep_fd)
            deep_fd = child_fd
    finally:
        os.close(deep_fd)

    # Link cycles and links out of the repository must be skipped safely.
    links = root / "links"
    links.mkdir()
    try:
        (links / "loop").symlink_to(links, target_is_directory=True)
        (links / "to-root").symlink_to(root.anchor, target_is_directory=True)
        (links / "to-zero").symlink_to("/dev/zero")
    except (OSError, NotImplementedError):
        pass

    # The pathological Ruby/Python import repetitions named in the backlog.
    ruby = root / "ruby"
    _write(ruby / "main.rb", 'require_relative "helper"\n' * 10_000)
    _write(ruby / "helper.rb", "module Helper; end\n")
    _write(root / "python" / "main.py", "import helper\n" * 10_000)
    _write(root / "python" / "helper.py", "VALUE = 1\n")

    # 100,000 tiny files, a common adversarial shape for per-file overhead.
    tiny = root / "many-tiny-files"
    tiny.mkdir()
    for index in range(100_000):
        (tiny / f"{index:06d}.txt").touch()

    # Large call-site count and a mutually recursive call graph.
    calls = "\n".join("target()" for _ in range(100_000))
    _write(
        root / "src" / "many-calls.py",
        "def target():\n    return None\n\ndef caller():\n" + "    " + calls.replace("\n", "\n    ") + "\n",
    )
    recursive = "\n".join(
        f"def f{index}():\n    f{(index + 1) % 10_000}()" for index in range(10_000)
    )
    _write(root / "src" / "recursive-cycle.py", recursive + "\n")
    unreadable = root / "src" / "unreadable.py"
    _write(unreadable, "value = 1\n")
    try:
        unreadable.chmod(0)
    except OSError:
        pass
    _write(root / "src" / "volatile.py", "initial = True\n")

    # Malformed API/config documents spanning the structured formats Aletheore
    # recognizes. Each must be skipped or reported, never crash the scan.
    _write(root / "openapi.yaml", "openapi: [not valid\n")
    _write(root / "schema.graphql", "type Query { field( }\n")
    _write(root / "service.proto", 'syntax = "proto3";\nmessage Broken { string x = ; }\n')
    _write(root / "main.tf", "resource \"broken\" { value = [ }\n")


@pytest.mark.skipif(os.name != "posix", reason="the release resource cap uses POSIX rlimits")
@pytest.mark.skipif(
    os.environ.get("ALETHEORE_RUN_HOSTILE_REPOSITORY_CORPUS") != "1",
    reason="run in the dedicated bounded-resource CI job",
)
# This opt-in adversarial corpus creates 100,000 files and runs a complete scan
# in a child with its own 300-second wall limit; the ordinary 120-second test
# timeout would kill the guard before that explicit resource bound can apply.
@pytest.mark.timeout(360)
def test_hostile_repository_scan_stays_bounded(tmp_path):
    # macOS has a small PATH_MAX; keep the corpus root short while still
    # letting pytest own cleanup of the generated tree.
    with tempfile.TemporaryDirectory(prefix="hc-", dir="/tmp") as temporary_root:
        repo = Path(temporary_root)
        _build_hostile_repo(repo)
        stop_writer = threading.Event()
        volatile = repo / "src" / "volatile.py"

        def mutate_while_scan_runs() -> None:
            payload = b"value = '" + b"x" * 4096 + b"'\n"
            while not stop_writer.is_set():
                try:
                    volatile.write_bytes(payload)
                except OSError:
                    pass
                stop_writer.wait(0.025)

        # Import and scan in a child so both time and address-space bounds are
        # enforceable even if a parser hangs or allocates without limit.
        child = r'''
import sys
import os
import shutil
import json
import subprocess
import tempfile
from pathlib import Path
from aletheore.evidence import scan_repository
from aletheore.static_analysis.openapi_contract_scanner import check_openapi_contracts
from aletheore.static_analysis.semgrep_scanner import _CUSTOM_RULES_DIR, _TAINT_MODELS_PATH
from aletheore.static_analysis.structured_syntax_scanner import check_structured_syntax
from aletheore.static_analysis.taint_models import materialize_semgrep_rules
import certifi
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
repo_path = Path(sys.argv[1])
os.environ.setdefault("SEMGREP_LOG_FILE", str(repo_path / "semgrep.log"))
os.environ.setdefault("SEMGREP_SETTINGS_FILE", str(repo_path / "semgrep-settings.yml"))
os.environ.setdefault("XDG_CACHE_HOME", str(repo_path / "semgrep-cache"))
contracts = check_openapi_contracts(repo_path, [])
assert contracts.get("findings") == []
assert any("openapi.yaml" in item and "invalid YAML" in item for item in contracts.get("tools_skipped", [])), contracts
structured = check_structured_syntax(repo_path)
assert any("schema.graphql: invalid GRAPHQL syntax" in item for item in structured.get("tools_skipped", [])), structured
assert any("main.tf: invalid HCL syntax" in item for item in structured.get("tools_skipped", [])), structured
semgrep = shutil.which("semgrep")
validation_skips = []
if semgrep:
    materialized_rules = materialize_semgrep_rules(_CUSTOM_RULES_DIR, _TAINT_MODELS_PATH)
    document_targets = [str(repo_path / name) for name in ("openapi.yaml", "schema.graphql", "service.proto", "main.tf")]
    semgrep_env = dict(os.environ)
    semgrep_env["SEMGREP_ENABLE_VERSION_CHECK"] = "0"
    document_result = subprocess.run(
        [semgrep, "scan", "--config", str(materialized_rules), "--metrics=off",
         "--disable-version-check", "--json", "--timeout", "10", *document_targets],
        cwd=repo_path, env=semgrep_env, capture_output=True, text=True,
        timeout=60, check=False,
    )
    assert document_result.returncode in (0, 1), document_result.stderr[-2000:]
    document_scan = json.loads(document_result.stdout)
    scanned = set((document_scan.get("paths") or {}).get("scanned") or [])
    skipped = {
        error.get("path") for error in document_scan.get("errors", [])
        if isinstance(error, dict) and isinstance(error.get("path"), str)
    }
    timeouts = (document_scan.get("time") or {}).get("fixpoint_timeouts") or []
    skipped.update(
        (item.get("location") or {}).get("path")
        for item in timeouts if isinstance(item, dict)
    )
    expected = set(document_targets)
    assert expected <= scanned | skipped, f"structured documents vanished from Semgrep evidence: {expected - scanned - skipped}"
else:
    validation_skips.append(
        "Semgrep is not installed; GraphQL/protobuf/Terraform rule scan skipped"
    )
protoc = shutil.which("protoc")
if protoc:
    with tempfile.TemporaryDirectory(prefix="hostile-proto-") as output_dir:
        proto_check = subprocess.run(
            [protoc, f"--proto_path={repo_path}", f"--descriptor_set_out={Path(output_dir) / 'out.pb'}", str(repo_path / "service.proto")],
            capture_output=True, text=True, timeout=15, check=False,
        )
    assert proto_check.returncode != 0, "malformed protobuf unexpectedly compiled"
    assert "Expected field number" in proto_check.stderr, proto_check.stderr
else:
    validation_skips.append("protoc is not installed; protobuf syntax validation skipped")
result = scan_repository(
    repo_path,
    check_vulnerabilities=False,
    scan_git_history=False,
    check_licenses=False,
    map_endpoints=False,
    map_schema=False,
    check_static_analysis=False,
    analyze_architecture=False,
    check_hotspots=False,
)
repository = result.get("repository")
assert repository is not None
assert result.get("scanned_at")
modules = repository.get("modules") or []
module_paths = {module.get("path") for module in modules}
unparseable = repository.get("unparseable_files") or []
unparseable_paths = {item.get("path") for item in unparseable if isinstance(item, dict)}
unreadable = repository.get("unreadable_files") or []
# A successful exit alone can hide an accidental blanket skip. Require both
# ordinary files to reach the module graph and deliberately hostile source
# files to be represented there or explicitly reported as unparseable.
expected_paths = {
    "src/large-line.py",
    "src/invalid-utf8.py",
    "src/bom.py",
    "src/crlf.py",
    "src/mixed-endings.py",
    "src/space and α.py",
    "src/odd\nname.py",
    "src/-leading-dash.py",
    "src/CON.py",
    "src/deep.py",
    "src/newlines.py",
    "src/many-calls.py",
    "src/recursive-cycle.py",
    "src/volatile.py",
}
missing = expected_paths - (module_paths | unparseable_paths)
assert not missing, f"hostile source files vanished from scan evidence: {sorted(missing)!r}"
assert "src/large-line.py" in unparseable_paths, "oversized source file was not explicitly skipped"
large_line_result = next(
    item for item in unparseable
    if isinstance(item, dict) and item.get("path") == "src/large-line.py"
)
assert "size limit" in large_line_result.get("reason", ""), large_line_result
assert "src/crlf.py" in module_paths, "ordinary source file was not analyzed"
assert "src/many-calls.py" in module_paths, "high-call-count source file was not analyzed"
oversized_manifest = next(
    (item for item in unreadable if item.get("path") == "package.json"),
    None,
)
assert oversized_manifest is not None, "oversized repository manifest was not reported as skipped"
assert "read limit" in oversized_manifest.get("reason", ""), oversized_manifest
for reason in validation_skips:
    print("VALIDATION SKIPPED:", reason)
'''

        def _limit_child() -> None:
            import resource

            if sys.platform.startswith("linux"):
                # Linux CI enforces the memory ceiling. macOS rejects lowering
                # RLIMIT_AS in subprocess pre-exec hooks under its sandbox, so
                # local macOS runs use the hard wall/CPU limits below.
                address_space = 2 * 1024 * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
            cpu_seconds = 240
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))

        env = dict(os.environ)
        source_root = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = source_root + os.pathsep + env.get("PYTHONPATH", "")
        env["ALETHEORE_DISABLE_PARALLEL_PARSE"] = "1"
        writer = threading.Thread(target=mutate_while_scan_runs, daemon=True)
        writer.start()
        try:
            completed = subprocess.run(
                [sys.executable, "-c", child, str(repo)],
                cwd=source_root,
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
                preexec_fn=_limit_child,
            )
        finally:
            stop_writer.set()
            writer.join(timeout=1)
        assert completed.returncode == 0, (
            f"hostile scan exited {completed.returncode}; stdout={completed.stdout[-2000:]}; "
            f"stderr head={completed.stderr[:4000]}; stderr tail={completed.stderr[-2000:]}"
        )
        _report_validation_skips(completed.stdout)
