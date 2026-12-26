from aletheore.map_search import search_map


def evidence():
    fn = lambda name, l0=1: {"name": name, "start_line": l0, "end_line": l0 + 3, "params": "()", "is_public": True}
    mod = lambda path, fns: {"path": path, "imports": [], "imported_by": [], "symbols": {"functions": [fn(n) for n in fns]}}
    return {
        "repository": {
            "modules": [
                mod("app/web/views.py", ["render_home", "parse_token"]),
                mod("app/web/forms.py", ["validate_form"]),
                mod("app/db/models.py", ["Model", "parse_row"]),
                mod("tests/test_views.py", ["test_render"]),
            ],
            "dependency_graph": {"edges": []},
            "dead_code": {"unreachable_modules": []},
            "api_endpoints": {"checked": True, "endpoints": [
                {"file": "app/web/views.py", "method": "GET", "path": "/users/{id}", "handler": "render_home"}]},
        },
        "git": {"hotspots": []},
        "security": {"secrets": {"findings": []}},
    }


def kinds(results):
    return [(r["kind"], r["label"]) for r in results]


def test_empty_or_blank_query_returns_nothing():
    assert search_map(evidence(), "") == []
    assert search_map(evidence(), "   ") == []


def test_finds_a_subsystem_by_name_and_jumps_to_it():
    hits = search_map(evidence(), "db")
    sub = [h for h in hits if h["kind"] == "subsystem"]
    assert sub and sub[0]["subsystem"] == "app/db"


def test_finds_files_and_functions_with_their_location():
    hits = search_map(evidence(), "parse")
    fns = {h["label"]: h for h in hits if h["kind"] == "function"}
    assert set(fns) == {"parse_token", "parse_row"}
    assert fns["parse_token"]["path"] == "app/web/views.py" and fns["parse_token"]["line"] == 1
    assert fns["parse_token"]["subsystem"] == "app/web"
    files = [h for h in search_map(evidence(), "forms") if h["kind"] == "file"]
    assert files[0]["path"] == "app/web/forms.py"


def test_finds_endpoints_by_route_or_method():
    hits = search_map(evidence(), "users")
    ep = [h for h in hits if h["kind"] == "endpoint"]
    assert ep and ep[0]["label"] == "GET /users/{id}" and ep[0]["path"] == "app/web/views.py"


def test_http_search_returns_client_source_and_endpoint_separately():
    item = evidence()
    item['repository']['http_clients'] = {'checked':True, 'calls':[
        {'file':'app/web/forms.py','line':12,'method':'GET','path':'/users/7','confidence':'inferred'},
        {'file':'tests/test_views.py','line':3,'method':'GET','path':'/users/7','confidence':'matched'}]}
    hits = search_map(item,'users')
    assert any(hit['kind']=='endpoint' for hit in hits)
    client = [hit for hit in hits if hit['kind']=='http_client']
    assert len(client) == 1 and client[0]['path']=='app/web/forms.py' and client[0]['line']==12
    assert client[0]['confidence']=='inferred'


def test_search_is_case_insensitive_and_prefers_exact_then_prefix():
    hits = search_map(evidence(), "MODEL")
    assert hits[0]["label"] == "Model"


def test_test_files_are_hidden_unless_asked():
    assert not [h for h in search_map(evidence(), "test_render") if h["kind"] == "function"]
    shown = search_map(evidence(), "test_render", include_tests=True)
    assert any(h["kind"] == "function" for h in shown)


def test_results_are_capped_and_never_name_a_scanner():
    many = evidence()
    many["repository"]["modules"] += [
        {"path": f"app/web/m{i}.py", "imports": [], "imported_by": [], "symbols": {"functions": []}} for i in range(80)]
    hits = search_map(many, "m", limit=25)
    assert len(hits) <= 25
    assert "semgrep" not in str(hits).lower()
