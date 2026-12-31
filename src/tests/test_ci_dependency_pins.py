"""The CI-only Semgrep lock overrides two of Semgrep's pins to get security fixes; keep the override installable."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def _locked(name: str) -> tuple[int, ...]:
    lock = (ROOT / "requirements-semgrep.lock.txt").read_text(encoding="utf-8")
    return _version(re.search(rf"^{name}==([\d.]+)", lock, re.M).group(1))


def test_semgrep_lock_has_the_patched_versions():
    assert _locked("mcp") >= (1, 30, 0)
    assert _locked("wcmatch") >= (13, 0)


def test_every_install_of_the_lock_skips_resolution():
    # pip rejects the overridden pins unless it takes the lock as it is
    workflow = (ROOT / ".github/workflows/semgrep-rules.yml").read_text(encoding="utf-8")
    installs = [line for line in workflow.splitlines() if "pip install" in line]
    assert installs and all("--no-deps" in line for line in installs)


def test_koa_benchmark_app_has_the_patched_version():
    lock = json.loads((ROOT / "benchmarks/otel-map/apps/koa_app/package-lock.json").read_text(encoding="utf-8"))
    assert _version(lock["packages"]["node_modules/koa"]["version"]) >= (3, 3, 1)
