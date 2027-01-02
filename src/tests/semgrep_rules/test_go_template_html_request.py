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


RULE_ID = "go-template-html-request"
SRC = Path(__file__).resolve().parents[2]
RULE = SRC / "aletheore" / "static_analysis" / "semgrep_rules" / f"{RULE_ID}.yaml"
FIXTURE_DIR = SRC / "tests" / "fixtures" / "semgrep"
# The plain import, html/template under another name, and a different package
# named template: Go allows one import of a name per file, so one file each.
FIXTURES = {
    "handlers.go": FIXTURE_DIR / f"{RULE_ID}.go",
    "aliased.go": FIXTURE_DIR / f"{RULE_ID}-alias.go",
    "other_package.go": FIXTURE_DIR / f"{RULE_ID}-other-package.go",
}
COPIES = [
    f"{directory}/{name}" for directory in ("production", "contest") for name in FIXTURES
]


@unittest.skipUnless(shutil.which("semgrep"), "optional Semgrep binary is not installed")
class GoTemplateHtmlRequestRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="aletheore-go-template-html-rule-")
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        cls.scan_root = root
        cls.repo = root / "repo"
        for rel in COPIES:
            target = cls.repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURES[target.name], target)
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
            raise AssertionError(f"Semgrep failed ({result.returncode}): {result.stderr}\n{result.stdout}")
        cls.payload = json.loads(result.stdout)

    @staticmethod
    def _annotated_lines(marker):
        """(copy, line) of the statements under each `// <marker>: <rule id>` comment."""
        return {
            (rel, index + 2)
            for rel in COPIES
            for index, line in enumerate(
                FIXTURES[Path(rel).name].read_text(encoding="utf-8").splitlines()
            )
            if line.strip() == f"// {marker}: {RULE_ID}"
        }

    def _relative_path(self, value):
        path = Path(value)
        if not path.is_absolute():
            path = self.scan_root / path
        return path.resolve().relative_to(self.repo.resolve()).as_posix()

    def test_exact_positive_and_negative_examples(self):
        expected = self._annotated_lines("ruleid")
        self.assertTrue(expected, "fixture must exercise positive matches")
        # A list, not a set: a call reported twice fails the comparison.
        actual = [
            (self._relative_path(item["path"]), item["start"]["line"])
            for item in self.payload["results"]
        ]
        self.assertCountEqual(actual, expected)
        self.assertTrue(all(item["check_id"].endswith(RULE_ID) for item in self.payload["results"]))

    def test_safe_conversions_are_not_reported(self):
        """The fixture's `// ok:` lines: a constant, a value escaped for its
        context, percent-encoded or sanitized, a number, a plain string left to
        html/template, data not from the request, another type's HTML method,
        and another package named template."""
        ok_lines = self._annotated_lines("ok")
        self.assertTrue(ok_lines, "fixture must exercise negative examples")
        reported = {
            (self._relative_path(item["path"]), item["start"]["line"])
            for item in self.payload["results"]
        }
        self.assertFalse(reported & ok_lines, f"reported a safe conversion: {sorted(reported & ok_lines)}")

    def _function_lines(self, name, marker="ruleid"):
        """Annotated statement lines inside `func <name>(` of the main fixture."""
        lines = FIXTURES["handlers.go"].read_text(encoding="utf-8").splitlines()
        start = next((i for i, line in enumerate(lines) if line.startswith(f"func {name}(")), None)
        self.assertIsNotNone(start, f"fixture function {name} is missing")
        end = lines.index("}", start)
        found = {
            i + 2 for i in range(start, end) if lines[i].strip() == f"// {marker}: {RULE_ID}"
        }
        if marker == "ruleid":
            self.assertTrue(found, f"{name} has no ruleid lines")
        return found

    def _assert_function_reported(self, name):
        reported = {
            item["start"]["line"]
            for item in self.payload["results"]
            if self._relative_path(item["path"]) == "production/handlers.go"
        }
        missing = self._function_lines(name) - reported
        self.assertFalse(missing, f"{name}: not reported at lines {sorted(missing)}")
        wrongly = self._function_lines(name, "ok") & reported
        self.assertFalse(wrongly, f"{name}: safe lines reported {sorted(wrongly)}")

    def test_escaped_value_through_variable_is_reported(self):
        self._assert_function_reported("escapedThroughVariable")

    def test_js_escaped_value_in_html_attribute_is_reported(self):
        self._assert_function_reported("jsEscapedIntoAttribute")

    def test_url_header_and_cookie_sources_are_reported(self):
        self._assert_function_reported("moreRequestSources")

    def test_template_url_conversions(self):
        self._assert_function_reported("urlConversions")

    def test_reported_at_medium_confidence(self):
        extras = [item["extra"] for item in self.payload["results"]]
        self.assertTrue(extras)
        self.assertEqual({extra["metadata"]["confidence"] for extra in extras}, {"MEDIUM"})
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
