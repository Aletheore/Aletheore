from aletheore.endpoints import map_api_endpoints

NUXT = '{"devDependencies": {"nuxt": "^3.14.0"}}'


def _routes(tmp_path, files, nuxt_project=True):
    if nuxt_project and not any(n.endswith("package.json") for n in files):
        (tmp_path / "package.json").write_text(NUXT, encoding="utf-8")
    for name, code in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code, encoding="utf-8")
    return sorted(
        (e["method"], e["path"])
        for e in map_api_endpoints(tmp_path)["endpoints"]
        if e["framework"] == "nuxt"
    )


def test_api_method_suffix_no_suffix_and_dynamic_parameter(tmp_path):
    files = {
        "server/api/hello.get.ts": "export default defineEventHandler(() => ({ ok: true }))\n",
        "server/api/users/[id].post.ts": "export default defineEventHandler(async (e) => ({}))\n",
        "server/api/hello.ts": "export default defineEventHandler(() => 'any')\n",
    }
    assert _routes(tmp_path, files) == [
        ("ANY", "/api/hello"),
        ("GET", "/api/hello"),
        ("POST", "/api/users/{id}"),
    ]


def test_server_routes_index_and_catch_all_segments(tmp_path):
    files = {
        "server/api/index.ts": "export default defineEventHandler(() => ({ ok: true }))\n",
        "server/api/users/index.get.ts": "export default defineEventHandler(() => [])\n",
        "server/api/v1.0/users.get.ts": "export default defineEventHandler(() => [])\n",
        "server/routes/index.ts": "export default defineEventHandler(() => 'home')\n",
        "server/routes/index.post.ts": "export default defineEventHandler(() => 'submit')\n",
        "server/routes/health.get.ts": "export default defineEventHandler(() => 'ok')\n",
        "server/routes/sitemap.xml.ts": "export default defineEventHandler(() => '<urlset/>')\n",
        "server/api/files/[...slug].delete.js": "export default defineEventHandler(() => ({}))\n",
        "server/api/fallback/[...].get.mjs": "export default defineEventHandler(() => ({}))\n",
        "server/routes/[[...slug]].ts": "export default defineEventHandler(() => ({}))\n",
        "server/api/opt/[[...]].ts": "export default defineEventHandler(() => ({}))\n",
        "server/api/items/[[id]].get.ts": "export default defineEventHandler(() => ({}))\n",
        "server/api/orgs/[user-id]/members.get.ts": "export default defineEventHandler(() => [])\n",
        "server/api/literal/[foo.bar].get.ts": "export default defineEventHandler(() => [])\n",
        "server/api/literal/[....].get.ts": "export default defineEventHandler(() => [])\n",
        "server/api/literal/[..foo].get.ts": "export default defineEventHandler(() => [])\n",
    }
    assert _routes(tmp_path, files) == [
        ("ANY", "/"),
        ("ANY", "/api"),
        ("ANY", "/api/opt/{...?}"),
        ("ANY", "/sitemap.xml"),
        ("ANY", "/{...slug?}"),
        ("DELETE", "/api/files/{...slug}"),
        ("GET", "/api/fallback/{...}"),
        ("GET", "/api/items/{id?}"),
        ("GET", "/api/literal/[....]"),
        ("GET", "/api/literal/[..foo]"),
        ("GET", "/api/literal/[foo.bar]"),
        ("GET", "/api/orgs/{user-id}/members"),
        ("GET", "/api/users"),
        ("GET", "/api/v1.0/users"),
        ("GET", "/health"),
        ("POST", "/"),
    ]


def test_comments_non_handlers_and_middleware_are_ignored(tmp_path):
    files = {
        "server/api/active.put.ts": "const x = 1\n\nexport default defineEventHandler(() => x)\n",
        "server/api/commented.get.ts": "// export default defineEventHandler(() => ({}))\n",
        "server/api/utils.ts": "export function helper() { return 1 }\n",
        "server/api/types.d.ts": "export default interface User { id: string }\n",
        "server/middleware/auth.ts": "export default defineEventHandler(() => {})\n",
        "server/utils/db.ts": "export default function connect() {}\n",
    }
    assert _routes(tmp_path, files) == [("PUT", "/api/active")]
    nuxt_entries = [e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "nuxt"]
    assert len(nuxt_entries) == 1
    assert {key: nuxt_entries[0][key] for key in ("method", "path", "framework", "file", "line", "handler")} == {
        "method": "PUT",
        "path": "/api/active",
        "framework": "nuxt",
        "file": "server/api/active.put.ts",
        "line": 3,
        "handler": "default",
    }


def test_requires_nuxt_dependency(tmp_path):
    files = {
        "package.json": '{"dependencies": {}, "scripts": {"nuxt": "nuxt dev"}}',
        "server/api/hello.get.ts": "export default defineEventHandler(() => ({}))\n",
        "server/routes/ping.ts": "export default defineEventHandler(() => 'pong')\n",
    }
    assert _routes(tmp_path, files, nuxt_project=False) == []
    for bad_manifest in ("{not valid json", "[]"):
        (tmp_path / "package.json").write_text(bad_manifest, encoding="utf-8")
        assert [e for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "nuxt"] == []


def test_nested_server_folders_without_package_and_monorepo_packages(tmp_path):
    files = {
        "package.json": '{"dependencies": {"nuxt": "^3.14.0"}}',
        "lib/server/api/not_a_route.ts": "export default defineEventHandler(() => ({}))\n",
        "apps/web/package.json": '{"dependencies": {"nuxt": "^3.14.0"}}',
        "apps/web/server/api/items.get.mts": "export default defineEventHandler(() => [])\n",
        "apps/docs/package.json": '{"dependencies": {"vitepress": "^1.0.0"}}',
        "apps/docs/server/api/ignored.get.ts": "export default defineEventHandler(() => [])\n",
    }
    assert _routes(tmp_path, files, nuxt_project=False) == [("GET", "/api/items")]


def test_named_as_default_export_and_cached_routes_recheck(tmp_path):
    files = {
        "package.json": NUXT,
        "server/api/a.patch.ts": "const handler = defineEventHandler(() => ({}))\nexport { handler as default }\n",
    }
    assert _routes(tmp_path, files, nuxt_project=False) == [("PATCH", "/api/a")]
    cached = {"server/api/a.patch.ts": map_api_endpoints(tmp_path)["endpoints"]}
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert map_api_endpoints(tmp_path, unchanged_endpoints=cached)["endpoints"] == []


def test_package_json_is_checked_once_per_scan_and_skipped_without_export(tmp_path, monkeypatch):
    import aletheore.endpoints as endpoints_mod

    calls = 0
    orig = endpoints_mod._is_nuxt_project

    def counting(folder):
        nonlocal calls
        calls += 1
        return orig(folder)

    monkeypatch.setattr(endpoints_mod, "_is_nuxt_project", counting)
    files = {
        "server/api/a.get.ts": "export default defineEventHandler(() => 1)\n",
        "server/api/b.post.ts": "export default defineEventHandler(() => 2)\n",
        "server/api/helper.ts": "export const x = 1\n",
    }
    assert _routes(tmp_path, files) == [("GET", "/api/a"), ("POST", "/api/b")]
    assert calls == 1


def test_optional_double_bracket_segments(tmp_path):
    files = {
        "server/routes/[[...slug]].ts": "export default defineEventHandler(() => ({}))\n",
        "server/routes/[[id]].ts": "export default defineEventHandler(() => ({}))\n",
        "server/routes/[[id]]/posts.ts": "export default defineEventHandler(() => ({}))\n",
        "server/api/opt/[[...]].ts": "export default defineEventHandler(() => ({}))\n",
        "server/api/items/[[user-id]].get.ts": "export default defineEventHandler(() => ({}))\n",
        "server/api/literal/[[foo.bar]].get.ts": "export default defineEventHandler(() => ({}))\n",
    }
    assert _routes(tmp_path, files) == [
        ("ANY", "/api/opt/{...?}"),
        ("ANY", "/{...slug?}"),
        ("ANY", "/{id?}"),
        ("ANY", "/{id?}/posts"),
        ("GET", "/api/items/{user-id?}"),
        ("GET", "/api/literal/[[foo.bar]]"),
    ]
