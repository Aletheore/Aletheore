import json
from pathlib import Path

from aletheore.scanner.graph import build_module_graph


def write(repo: Path, rel: str, text: str = "") -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def imports_of(repo: Path) -> dict[str, list[str]]:
    modules, _, _ = build_module_graph(repo)
    return {m["path"]: sorted(m["imports"]) for m in modules}


def test_exports_flatten_keeps_condition_priority_without_recursion():
    from aletheore.scanner.js_resolve import _flatten

    target = {
        "require": ["./cjs.js", {"default": "./fallback.js"}],
        "import": {"default": "./esm.js"},
    }

    assert _flatten(target, ["import", "require", "default"]) == [
        "./esm.js", "./cjs.js", "./fallback.js"
    ]


def test_exports_flatten_caps_adversarial_nesting(monkeypatch, caplog):
    from aletheore.scanner import js_resolve

    monkeypatch.setattr(js_resolve, "_MAX_EXPORTS_DEPTH", 2)
    target = {"import": {"default": {"require": "./too-deep.js"}}}

    assert js_resolve._flatten(target, ["import", "default", "require"]) == []
    assert "nesting limit" in caplog.text


def test_workspace_package_exports_with_custom_condition(tmp_path):
    repo = tmp_path / "r"
    write(repo, "pnpm-workspace.yaml", "packages:\n  - packages/*\n")
    write(repo, "tsconfig.json", '{ // comment\n "compilerOptions": {"customConditions": ["@x/source"],},\n}')
    write(
        repo,
        "packages/lib/package.json",
        json.dumps(
            {
                "name": "lib",
                "exports": {
                    ".": {"@x/source": "./src/index.ts", "import": "./dist/index.js"},
                    "./sub": {"@x/source": "./src/sub/index.ts", "import": "./dist/sub.js"},
                },
            }
        ),
    )
    write(repo, "packages/lib/src/index.ts", "export const a = 1;\n")
    write(repo, "packages/lib/src/sub/index.ts", "export const b = 1;\n")
    write(repo, "packages/app/main.ts", "import { a } from 'lib';\nimport { b } from 'lib/sub';\nimport z from 'external';\n")
    got = imports_of(repo)
    assert got["packages/app/main.ts"] == ["packages/lib/src/index.ts", "packages/lib/src/sub/index.ts"]


def test_self_reference_and_main_fallback_without_exports(tmp_path):
    repo = tmp_path / "r"
    write(repo, "package.json", json.dumps({"name": "pkg", "main": "./lib/entry.js"}))
    write(repo, "lib/entry.js", "module.exports = {};\n")
    write(repo, "lib/util.js", "module.exports = {};\n")
    write(repo, "test/a.js", "const p = require('pkg');\nconst u = require('pkg/lib/util.js');\n")
    got = imports_of(repo)
    assert got["test/a.js"] == ["lib/entry.js", "lib/util.js"]


def test_exports_condition_order_prefers_existing_import_target(tmp_path):
    repo = tmp_path / "r"
    write(
        repo,
        "package.json",
        json.dumps({"name": "ax", "exports": {".": {"types": "./index.d.ts", "default": {"require": "./dist/ax.cjs", "default": "./index.js"}}}}),
    )
    write(repo, "index.js", "export default 1;\n")
    write(repo, "t.js", "import ax from 'ax';\n")
    assert imports_of(repo)["t.js"] == ["index.js"]


def test_exports_wildcard_subpath(tmp_path):
    repo = tmp_path / "r"
    write(repo, "package.json", json.dumps({"name": "w", "exports": {"./locales/*": "./src/locales/*.ts"}}))
    write(repo, "src/locales/en.ts", "export default {};\n")
    write(repo, "a.ts", "import en from 'w/locales/en';\n")
    assert imports_of(repo)["a.ts"] == ["src/locales/en.ts"]


def test_tsconfig_paths_and_base_url(tmp_path):
    repo = tmp_path / "r"
    write(repo, "tsconfig.json", json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"@app/*": ["src/app/*"]}}}))
    write(repo, "src/app/util.ts", "export const u = 1;\n")
    write(repo, "src/other.ts", "export const o = 1;\n")
    write(repo, "src/main.ts", "import { u } from '@app/util';\nimport { o } from 'src/other';\n")
    assert imports_of(repo)["src/main.ts"] == ["src/app/util.ts", "src/other.ts"]


def test_tsconfig_extends_paths_relative_to_parent(tmp_path):
    repo = tmp_path / "r"
    write(repo, "tsconfig.base.json", json.dumps({"compilerOptions": {"paths": {"~/*": ["./src/*"]}}}))
    write(repo, "tsconfig.json", json.dumps({"extends": "./tsconfig.base.json"}))
    write(repo, "src/x.ts", "export const x = 1;\n")
    write(repo, "src/y.ts", "import { x } from '~/x';\n")
    assert imports_of(repo)["src/y.ts"] == ["src/x.ts"]


def test_external_package_never_resolves_into_node_modules(tmp_path):
    repo = tmp_path / "r"
    write(repo, "package.json", json.dumps({"name": "me"}))
    write(repo, "node_modules/react/index.js", "x\n")
    write(repo, "a.js", "import r from 'react';\nimport f from 'fs';\nimport n from 'node:path';\n")
    assert imports_of(repo)["a.js"] == []


def test_module_extensions_are_scanned_and_resolved(tmp_path):
    repo = tmp_path / "r"
    write(repo, "a.cjs", "const b = require('./b.cjs');\n")
    write(repo, "b.cjs", "module.exports = 1;\n")
    write(repo, "c.mjs", "import './d.mjs';\nexport const c = 1;\n")
    write(repo, "d.mjs", "export const d = 1;\n")
    write(repo, "e.mts", "import { f } from './f.mjs';\n")
    write(repo, "f.mts", "export const f = 1;\n")
    write(repo, "g.cts", "import h = require('./h.cjs');\n")
    write(repo, "h.cts", "export const h = 1;\n")
    modules, _, _ = build_module_graph(repo)
    langs = {m["path"]: m["language"] for m in modules}
    assert langs == {
        "a.cjs": "javascript", "b.cjs": "javascript", "c.mjs": "javascript", "d.mjs": "javascript",
        "e.mts": "typescript", "f.mts": "typescript", "g.cts": "typescript", "h.cts": "typescript",
    }
    got = {m["path"]: m["imports"] for m in modules}
    assert got["a.cjs"] == ["b.cjs"]
    assert got["c.mjs"] == ["d.mjs"]
    assert got["e.mts"] == ["f.mts"]


def _js_repo(tmp_path, files):
    repo = tmp_path / "jsr"
    for rel, body in files.items():
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)
    modules, _, _ = build_module_graph(repo)
    return {m["path"]: set(m["imports"]) for m in modules}


def test_require_of_the_package_directory_resolves_to_its_package_json_main(tmp_path):
    imp = _js_repo(tmp_path, {
        "package.json": '{"name": "pkg", "main": "pkg.js"}',
        "pkg.js": "module.exports = {}\n",
        "test/a.test.js": "const pkg = require('..')\n",
    })
    assert imp["test/a.test.js"] == {"pkg.js"}


def test_a_directory_import_prefers_package_json_main_over_an_index_file(tmp_path):
    imp = _js_repo(tmp_path, {
        "lib/package.json": '{"main": "./entry.js"}',
        "lib/entry.js": "module.exports = 1\n",
        "lib/index.js": "module.exports = 2\n",
        "app.js": "const lib = require('./lib')\n",
    })
    assert imp["app.js"] == {"lib/entry.js"}


def test_package_json_main_resolves_when_manifest_exceeds_one_megabyte(tmp_path):
    manifest = '{"main":"entry.js","padding":"' + ("x" * 1_000_001) + '"}'
    imp = _js_repo(tmp_path, {
        "pkg/package.json": manifest,
        "pkg/entry.js": "module.exports = 1\n",
        "app.js": "const p = require('./pkg')\n",
    })
    assert imp["app.js"] == {"pkg/entry.js"}


def test_an_extensionless_import_of_a_declaration_file_resolves_to_it(tmp_path):
    imp = _js_repo(tmp_path, {
        "types/context.d.ts": "export interface Ctx {}\n",
        "types/route.d.ts": "import { Ctx } from './context'\nexport type R = Ctx\n",
    })
    assert imp["types/route.d.ts"] == {"types/context.d.ts"}


def test_a_source_file_wins_over_a_declaration_file_of_the_same_name(tmp_path):
    imp = _js_repo(tmp_path, {
        "a.ts": "export const x = 1\n",
        "a.d.ts": "export declare const x: number\n",
        "b.ts": "import { x } from './a'\n",
    })
    assert imp["b.ts"] == {"a.ts"}


def test_a_dot_js_specifier_resolves_to_the_declaration_file_when_there_is_no_source(tmp_path):
    imp = _js_repo(tmp_path, {
        "types/options.d.ts": "export interface Options {}\n",
        "index.d.ts": "import { Options } from './types/options.js'\nexport type X = Options\n",
    })
    assert imp["index.d.ts"] == {"types/options.d.ts"}


def test_a_directory_import_can_resolve_to_an_index_declaration_file(tmp_path):
    imp = _js_repo(tmp_path, {
        "test-dts/index.d.ts": "export declare const a: number\n",
        "test-dts/store.test-d.ts": "import { a } from '.'\nexport const b = a\n",
    })
    assert imp["test-dts/store.test-d.ts"] == {"test-dts/index.d.ts"}


def test_package_json_main_cannot_leave_the_package_directory(tmp_path):
    imp = _js_repo(tmp_path, {
        "outside.js": "module.exports = 1\n",
        "pkg/package.json": '{"main": "../outside.js"}',
        "app.js": "const p = require('./pkg')\n",
    })
    assert imp["app.js"] == set()


def test_package_json_main_naming_a_directory_resolves_to_its_index(tmp_path):
    imp = _js_repo(tmp_path, {
        "pkg/package.json": '{"main": "./lib"}',
        "pkg/lib/index.js": "module.exports = 1\n",
        "app.js": "const p = require('./pkg')\n",
    })
    assert imp["app.js"] == {"pkg/lib/index.js"}


def test_package_json_main_naming_a_js_file_resolves_to_its_ts_source(tmp_path):
    imp = _js_repo(tmp_path, {
        "pkg/package.json": '{"main": "lib/index.js"}',
        "pkg/lib/index.ts": "export const a = 1\n",
        "app.js": "const p = require('./pkg')\n",
    })
    assert imp["app.js"] == {"pkg/lib/index.ts"}
