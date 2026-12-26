"""Real-engine regression tests; also runnable without installing Aletheore.

CI invokes this file directly after installing the pinned Semgrep environment.
The ordinary pytest suite skips these tests when the optional scanner is absent.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

try:
    from .rule_test_utils import materialize_rule
except ImportError:
    from rule_test_utils import materialize_rule


RULE_ID = "js-open-redirect-express"
SRC = Path(__file__).resolve().parents[2]
RULE = SRC / "aletheore" / "static_analysis" / "semgrep_rules" / f"{RULE_ID}.yaml"
FIXTURE = SRC / "tests" / "fixtures" / "semgrep" / f"{RULE_ID}.js"
COPIES = ["production/run.js", "contest/run.js"]
STATIC_ASSET = "static/map.js"
BUNDLED_ASSET = "bundled/vendor.umd.js"


@unittest.skipUnless(shutil.which("semgrep"), "optional Semgrep binary is not installed")
class JsOpenRedirectExpressRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="aletheore-js-open-redirect-rule-")
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.scan_root = root
        cls.repo = root / "repo"
        # The isolated Semgrep job has no tree-sitter, so load only the
        # shared taint compiler rather than importing the full package.
        cls.compiled_rule = materialize_rule(RULE, root)
        for rel in COPIES + ["test/run.js", "tests/run.js"]:
            target = cls.repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURE, target)
        asset = cls.repo / STATIC_ASSET
        asset.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURE, asset)
        bundled_asset = cls.repo / BUNDLED_ASSET
        bundled_asset.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURE, bundled_asset)
        env = dict(os.environ)
        env.pop("SEMGREP_APP_TOKEN", None)
        env.update({
            "SEMGREP_ENABLE_VERSION_CHECK": "0",
            "SEMGREP_LOG_FILE": str(root / "semgrep.log"),
            "SEMGREP_SETTINGS_FILE": str(root / "settings.yml"),
            "XDG_CACHE_HOME": str(root / "cache"),
        })
        # Semgrep's OCaml entry point also initializes its CA store for local
        # scans. Respect an explicit bundle; otherwise use its certifi dependency.
        if "SSL_CERT_FILE" not in env:
            import certifi
            env["SSL_CERT_FILE"] = certifi.where()
        binary = str(Path(shutil.which("semgrep")).absolute())
        result = subprocess.run(
            [binary, "scan", "--config", str(cls.compiled_rule), "--metrics=off",
             "--disable-version-check", "--strict", "--json", str(cls.repo)],
            cwd=root, env=env, capture_output=True, text=True, timeout=90,
        )
        if result.returncode != 0:
            raise AssertionError(f"Semgrep failed ({result.returncode}): {result.stderr}\n{result.stdout}")
        cls.payload = json.loads(result.stdout)

    def _relative_path(self, value):
        path = Path(value)
        if not path.is_absolute():
            path = self.scan_root / path
        return path.resolve().relative_to(self.repo.resolve()).as_posix()

    def test_exact_positive_and_negative_examples(self):
        expected_lines = {
            index + 2
            for index, line in enumerate(FIXTURE.read_text(encoding="utf-8").splitlines())
            if f"// ruleid: {RULE_ID}" in line
        }
        self.assertTrue(expected_lines, "fixture must exercise positive matches")
        expected = {(path, line) for path in COPIES for line in expected_lines}
        actual = [
            (self._relative_path(item["path"]), item["start"]["line"])
            for item in self.payload["results"]
        ]
        self.assertCountEqual(actual, expected)
        self.assertTrue(all(item["check_id"].endswith(RULE_ID) for item in self.payload["results"]))

    def test_safe_shapes_are_not_reported(self):
        reported = {item["start"]["line"] for item in self.payload["results"]}
        ok_lines = {
            index + 2
            for index, line in enumerate(FIXTURE.read_text(encoding="utf-8").splitlines())
            if f"// ok: {RULE_ID}" in line
        }
        self.assertTrue(ok_lines, "fixture must exercise negative examples")
        self.assertFalse(reported & ok_lines, f"reported a safe shape: {reported & ok_lines}")

    def test_server_redirect_rule_ignores_static_browser_assets(self):
        reported_paths = {self._relative_path(item["path"]) for item in self.payload["results"]}
        self.assertNotIn(STATIC_ASSET, reported_paths)
        self.assertNotIn(BUNDLED_ASSET, reported_paths)
        scanned = {self._relative_path(path) for path in self.payload["paths"]["scanned"]}
        self.assertNotIn(STATIC_ASSET, scanned)
        self.assertNotIn(BUNDLED_ASSET, scanned)

    def test_reported_severity_and_confidence(self):
        extras = [item["extra"] for item in self.payload["results"]]
        self.assertTrue(extras)
        self.assertEqual({extra["metadata"]["confidence"] for extra in extras}, {"HIGH"})
        self.assertEqual({extra["severity"] for extra in extras}, {"ERROR"})

    def test_supported_js_files_parse_without_errors(self):
        self.assertEqual(self.payload["errors"], [])
        scanned = {self._relative_path(path) for path in self.payload["paths"]["scanned"]}
        self.assertEqual(scanned, set(COPIES))


if __name__ == "__main__":
    if shutil.which("semgrep") is None:
        raise SystemExit("Install Semgrep before running the rule regression suite")
    unittest.main()
