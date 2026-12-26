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

# One rule file holds two rules: unsafe_load at MEDIUM confidence, and plain
# load at LOW confidence (safe by default since Psych 4 / Ruby 3.1).
RULE_ID = "ruby-yaml-unsafe-load-untrusted"
PLAIN_LOAD_RULE_ID = "ruby-yaml-load-untrusted"
RULE_IDS = (RULE_ID, PLAIN_LOAD_RULE_ID)
SRC = Path(__file__).resolve().parents[2]
RULE = SRC / "aletheore" / "static_analysis" / "semgrep_rules" / f"{RULE_ID}.yaml"
FIXTURE = SRC / "tests" / "fixtures" / "semgrep" / f"{RULE_ID}.rb"


@unittest.skipUnless(shutil.which("semgrep"), "optional Semgrep binary is not installed")
class RubyYamlUnsafeLoadRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="aletheore-ruby-yaml-rule-")
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.scan_root = root
        cls.repo = root / "repo"
        # Include a directory containing "test" as a substring, the same way the
        # Java rule test does: exclusions must not hide application code in
        # contest/, while test/ and tests/ stay excluded.
        for rel in ["production/load.rb", "contest/load.rb",
                    "test/load.rb", "tests/load.rb"]:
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
        binary = str(Path(shutil.which("semgrep")).absolute())
        result = subprocess.run(
            [binary, "scan", "--config", str(RULE), "--metrics=off",
             "--disable-version-check", "--strict", "--json", str(cls.repo)],
            cwd=root, env=env, capture_output=True, text=True, timeout=90,
        )
        if result.returncode != 0:
            raise AssertionError(
                f"Semgrep failed ({result.returncode}): {result.stderr}\n{result.stdout}")
        cls.payload = json.loads(result.stdout)

    @staticmethod
    def _annotated_lines(marker):
        """Line numbers of the code each `# <marker>` comment annotates: the next
        line that is not itself a comment, so annotations can be stacked."""
        lines = FIXTURE.read_text(encoding="utf-8").splitlines()
        annotated = set()
        for index, line in enumerate(lines):
            if line.strip() != f"# {marker}":
                continue
            target = index + 1
            while lines[target].lstrip().startswith("#"):
                target += 1
            annotated.add(target + 1)
        return annotated

    def _relative_path(self, value):
        path = Path(value)
        if not path.is_absolute():
            path = self.scan_root / path
        return path.resolve().relative_to(self.repo.resolve()).as_posix()

    def test_exact_positive_and_negative_examples(self):
        expected = set()
        for rule_id in RULE_IDS:
            expected_lines = self._annotated_lines(f"ruleid: {rule_id}")
            self.assertTrue(expected_lines, f"fixture must exercise positive matches for {rule_id}")
            expected |= {
                (path, line, rule_id)
                for path in ["production/load.rb", "contest/load.rb"]
                for line in expected_lines
            }
        actual = [
            (self._relative_path(item["path"]), item["start"]["line"],
             item["check_id"].rsplit(".", 1)[-1])
            for item in self.payload["results"]
        ]
        self.assertCountEqual(actual, expected)

    def test_safe_shapes_are_not_reported(self):
        """The fixture's `# ok:` lines: safe_load, a literal, YAML.dump output,
        and a value from a constant."""
        for rule_id in RULE_IDS:
            reported = {
                item["start"]["line"] for item in self.payload["results"]
                if item["check_id"].endswith(rule_id)
            }
            ok_lines = self._annotated_lines(f"ok: {rule_id}")
            self.assertTrue(ok_lines, f"fixture must exercise negative examples for {rule_id}")
            self.assertFalse(reported & ok_lines,
                             f"{rule_id} reported a safe shape: {reported & ok_lines}")

    def test_plain_load_is_reported_at_lower_confidence(self):
        by_rule = {}
        for item in self.payload["results"]:
            by_rule[item["check_id"].rsplit(".", 1)[-1]] = item["extra"]
        self.assertEqual(by_rule[RULE_ID]["metadata"]["confidence"], "MEDIUM")
        self.assertEqual(by_rule[RULE_ID]["severity"], "ERROR")
        self.assertEqual(by_rule[PLAIN_LOAD_RULE_ID]["metadata"]["confidence"], "LOW")
        self.assertEqual(by_rule[PLAIN_LOAD_RULE_ID]["severity"], "WARNING")

    def test_supported_ruby_files_parse_without_errors(self):
        self.assertEqual(self.payload["errors"], [])
        scanned = {self._relative_path(path) for path in self.payload["paths"]["scanned"]}
        self.assertEqual(scanned, {"production/load.rb", "contest/load.rb"})


if __name__ == "__main__":
    if shutil.which("semgrep") is None:
        raise SystemExit("Install Semgrep before running the rule regression suite")
    unittest.main()
