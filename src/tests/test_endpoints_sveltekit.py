from aletheore.endpoints import map_api_endpoints

KIT = '{"devDependencies": {"@sveltejs/kit": "^2.0.0"}}'


def _routes(tmp_path, files):
    for name, code in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code, encoding="utf-8")
    return sorted((e["method"], e["path"]) for e in map_api_endpoints(tmp_path)["endpoints"] if e["framework"] == "sveltekit")


def test_server_routes(tmp_path):
    files = {
        "package.json": KIT,
        "src/routes/api/items/+server.ts": "export async function GET() {}\nexport async function POST({ request }) {}\n",
        "src/routes/+server.js": "export const DELETE = () => {}\n",
    }
    assert _routes(tmp_path, files) == [("DELETE", "/"), ("GET", "/api/items"), ("POST", "/api/items")]


def test_groups_and_parameters(tmp_path):
    files = {
        "package.json": KIT,
        "src/routes/(app)/items/[id]/+server.ts": "export function PUT() {}\n",
        "src/routes/[[lang]]/docs/[...path]/+server.ts": "export function GET() {}\n",
        "src/routes/n/[id=integer]/+server.ts": "export function PATCH() {}\n",
    }
    assert _routes(tmp_path, files) == [("GET", "/{lang?}/docs/{...path}"), ("PATCH", "/n/{id}"), ("PUT", "/items/{id}")]


def test_fallback_answers_any_method(tmp_path):
    files = {"package.json": KIT, "src/routes/a/+server.ts": "export const fallback = () => {}\n"}
    assert _routes(tmp_path, files) == [("ANY", "/a")]


def test_comments_and_other_route_files_are_ignored(tmp_path):
    files = {
        "package.json": KIT,
        "src/routes/a/+server.ts": "// export function DELETE() {}\nexport function GET() {}\n",
        "src/routes/a/+page.server.ts": "export function POST() {}\n",
    }
    assert _routes(tmp_path, files) == [("GET", "/a")]


def test_requires_sveltekit_dependency(tmp_path):
    files = {"package.json": '{"dependencies": {}}', "src/routes/a/+server.ts": "export function GET() {}\n"}
    assert _routes(tmp_path, files) == []


def test_monorepo_package(tmp_path):
    files = {
        "apps/web/package.json": KIT,
        "apps/web/src/routes/a/+server.ts": "export function GET() {}\n",
        "apps/other/src/routes/b/+server.ts": "export function GET() {}\n",
    }
    assert _routes(tmp_path, files) == [("GET", "/a")]


def test_fallback_in_export_list_or_let(tmp_path):
    files = {
        "package.json": KIT,
        "src/routes/a/+server.ts": "const fallback = () => {}\nexport { fallback }\n",
        "src/routes/b/+server.ts": "export let fallback = () => {}\n",
    }
    assert _routes(tmp_path, files) == [("ANY", "/a"), ("ANY", "/b")]


def test_cached_routes_are_rechecked_when_the_dependency_is_removed(tmp_path):
    files = {"package.json": KIT, "src/routes/a/+server.ts": "export function GET() {}\n"}
    assert _routes(tmp_path, files) == [("GET", "/a")]
    cached = {"src/routes/a/+server.ts": map_api_endpoints(tmp_path)["endpoints"]}
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert map_api_endpoints(tmp_path, unchanged_endpoints=cached)["endpoints"] == []
