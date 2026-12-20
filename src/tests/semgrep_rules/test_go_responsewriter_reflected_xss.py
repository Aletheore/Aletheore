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


RULE_ID = "go-responsewriter-reflected-xss"
SRC = Path(__file__).resolve().parents[2]
RULE = SRC / "aletheore" / "static_analysis" / "semgrep_rules" / f"{RULE_ID}.yaml"
FIXTURE = SRC / "tests" / "fixtures" / "semgrep" / f"{RULE_ID}.go"
COPIES = ["production/handlers.go", "contest/handlers.go"]


@unittest.skipUnless(shutil.which("semgrep"), "optional Semgrep binary is not installed")
class GoResponseWriterReflectedXssRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="aletheore-go-xss-rule-")
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.scan_root = root
        config = materialize_rule(RULE, root)
        cls.repo = root / "repo"
        for rel in COPIES:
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
            [binary, "scan", "--config", str(config), "--metrics=off",
             "--disable-version-check", "--strict", "--json", str(cls.repo)],
            cwd=root, env=env, capture_output=True, text=True, timeout=90,
        )
        if result.returncode != 0:
            raise AssertionError(f"Semgrep failed ({result.returncode}): {result.stderr}\n{result.stdout}")
        cls.payload = json.loads(result.stdout)

    @staticmethod
    def _annotated_lines(marker):
        """Line numbers of the statements under each `// <marker>: <rule id>` comment."""
        return {
            index + 2 for index, line in enumerate(FIXTURE.read_text(encoding="utf-8").splitlines())
            if line.strip() == f"// {marker}: {RULE_ID}"
        }

    def _relative_path(self, value):
        path = Path(value)
        if not path.is_absolute():
            path = self.scan_root / path
        return path.resolve().relative_to(self.repo.resolve()).as_posix()

    def test_exact_positive_and_negative_examples(self):
        expected_lines = self._annotated_lines("ruleid")
        self.assertTrue(expected_lines, "fixture must exercise positive matches")
        expected = {(path, line) for path in COPIES for line in expected_lines}
        # A list, not a set: a call reported twice fails the comparison.
        actual = [
            (self._relative_path(item["path"]), item["start"]["line"])
            for item in self.payload["results"]
        ]
        self.assertCountEqual(actual, expected)
        self.assertTrue(all(item["check_id"].endswith(RULE_ID) for item in self.payload["results"]))

    def test_safe_writes_are_not_reported(self):
        """The fixture's `// ok:` lines: an escaped value, a constant, the JSON
        encoder, a response with a Content-Type that is not markup, a number,
        html/template, and a writer that is not the response."""
        ok_lines = self._annotated_lines("ok")
        self.assertTrue(ok_lines, "fixture must exercise negative examples")
        reported = {item["start"]["line"] for item in self.payload["results"]}
        self.assertFalse(reported & ok_lines, f"reported a safe write: {sorted(reported & ok_lines)}")

    def test_reported_at_low_confidence(self):
        extras = [item["extra"] for item in self.payload["results"]]
        self.assertTrue(extras)
        self.assertEqual({extra["metadata"]["confidence"] for extra in extras}, {"LOW"})
        self.assertEqual({extra["severity"] for extra in extras}, {"WARNING"})

    def test_supported_go_files_parse_without_errors(self):
        self.assertEqual(self.payload["errors"], [])
        scanned = {
            self._relative_path(path)
            for path in self.payload["paths"]["scanned"]
        }
        self.assertEqual(scanned, set(COPIES))


if __name__ == "__main__":
    if shutil.which("semgrep") is None:
        raise SystemExit("Install Semgrep before running the rule regression suite")
    unittest.main()
