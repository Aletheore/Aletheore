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


RULE_ID = "ruby-shell-command-request"
from aletheore.static_analysis.taint_models import materialize_semgrep_rules

SRC = Path(__file__).resolve().parents[2]
RULE = SRC / "aletheore" / "static_analysis" / "semgrep_rules" / f"{RULE_ID}.yaml"
FIXTURE = SRC / "tests" / "fixtures" / "semgrep" / f"{RULE_ID}.rb"
COPIES = ["production/run.rb", "contest/run.rb"]


@unittest.skipUnless(shutil.which("semgrep"), "optional Semgrep binary is not installed")
class RubyShellCommandRequestRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="aletheore-ruby-shell-rule-")
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.scan_root = root
        cls.repo = root / "repo"
        for rel in COPIES + ["test/run.rb", "tests/run.rb"]:
            target = cls.repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURE, target)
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
        # The rule names shared taint models; expand them the way the scanner does before Semgrep reads it.
        rules_dir = root / "rules"
        rules_dir.mkdir()
        shutil.copyfile(RULE, rules_dir / RULE.name)
        config = materialize_semgrep_rules(rules_dir, SRC / "aletheore" / "static_analysis" / "taint_models.yaml", root)
        binary = str(Path(shutil.which("semgrep")).absolute())
        result = subprocess.run(
            [binary, "scan", "--config", str(config), "--metrics=off",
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
            if f"# ruleid: {RULE_ID}" in line
        }
        self.assertTrue(expected_lines, "fixture must exercise positive matches")
        expected = {(path, line) for path in COPIES for line in expected_lines}
        actual = [
            (self._relative_path(item["path"]), item["start"]["line"])
            for item in self.payload["results"]
        ]
        self.assertCountEqual(actual, expected)
        self.assertTrue(all(item["check_id"].endswith(RULE_ID) for item in self.payload["results"]))

    def test_safe_commands_are_not_reported(self):
        reported = {item["start"]["line"] for item in self.payload["results"]}
        ok_lines = {
            index + 2
            for index, line in enumerate(FIXTURE.read_text(encoding="utf-8").splitlines())
            if f"# ok: {RULE_ID}" in line
        }
        self.assertTrue(ok_lines, "fixture must exercise negative examples")
        self.assertFalse(reported & ok_lines, f"reported a safe command: {sorted(reported & ok_lines)}")

    def test_reported_severity_and_confidence(self):
        extras = [item["extra"] for item in self.payload["results"]]
        self.assertTrue(extras)
        self.assertEqual({extra["metadata"]["confidence"] for extra in extras}, {"HIGH"})
        self.assertEqual({extra["severity"] for extra in extras}, {"ERROR"})

    def test_supported_ruby_files_parse_without_errors(self):
        self.assertEqual(self.payload["errors"], [])
        scanned = {self._relative_path(path) for path in self.payload["paths"]["scanned"]}
        self.assertEqual(scanned, set(COPIES))


if __name__ == "__main__":
    if shutil.which("semgrep") is None:
        raise SystemExit("Install Semgrep before running the rule regression suite")
    unittest.main()
