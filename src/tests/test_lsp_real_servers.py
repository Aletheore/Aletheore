"""Smoke tests against REAL language servers. Skipped unless the server is on PATH, so the normal suite is unaffected;
the lsp-real-servers workflow installs pyright and typescript-language-server on Linux, macOS and Windows."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from aletheore import lsp_bridge as B


def _have(*names):
    return any(shutil.which(n) for n in names)


class RealServers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lspreal ")  # space on purpose
        for k in [k for k in os.environ if k.startswith("ALETHEORE_LSP_") and k not in ("ALETHEORE_LSP_PATH",)]:
            os.environ.pop(k)
        os.environ["ALETHEORE_LSP_WARM"] = "90"
        B.close_all()

    def tearDown(self):
        B.close_all()
        shutil.rmtree(self.tmp, ignore_errors=True)

    @unittest.skipUnless(_have("pyright-langserver"), "pyright-langserver not installed")
    def test_python_pyright_separates_same_name_declarations(self):
        r = Path(self.tmp) / "repo"; (r / "pkg").mkdir(parents=True)
        (r / "pkg" / "__init__.py").write_text("")
        (r / "pkg" / "a.py").write_text("def helper():\n    return 1\n")
        (r / "pkg" / "other.py").write_text("def helper():\n    return 2\n")
        (r / "pkg" / "use_a.py").write_text("from pkg.a import helper\n\n\ndef go():\n    return helper()\n")
        (r / "pkg" / "use_other.py").write_text("from pkg.other import helper\n\n\ndef go2():\n    return helper()\n")
        a = B.references(r, "pkg/a.py", 1, "helper")
        self.assertIn(a["status"], ("ok", "partial"), a)
        found = set(a["primary"]) | set(a["verified"])
        self.assertIn("pkg/use_a.py", found)
        self.assertNotIn("pkg/use_other.py", found)

    @unittest.skipUnless(_have("typescript-language-server"), "typescript-language-server not installed")
    def test_typescript_server_finds_callers(self):
        r = Path(self.tmp) / "repo"; (r / "src").mkdir(parents=True)
        (r / "tsconfig.json").write_text('{"compilerOptions":{"target":"es2020","module":"commonjs"},"include":["src"]}')
        (r / "src" / "lib.ts").write_text("export function compute(x: number): number {\n  return x + 1;\n}\n")
        (r / "src" / "main.ts").write_text("import { compute } from './lib';\nexport const y = compute(2);\n")
        a = B.references(r, "src/lib.ts", 1, "compute")
        self.assertIn(a["status"], ("ok", "partial"), a)
        self.assertIn("src/main.ts", set(a["primary"]) | set(a["verified"]))


if __name__ == "__main__":
    unittest.main()
