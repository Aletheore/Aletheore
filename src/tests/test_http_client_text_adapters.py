import pytest

from aletheore.http_client_calls import _text_http_calls


def test_every_text_route_suffix_has_an_http_client_adapter():
    from aletheore.http_client_calls import _LANGUAGES, _TEXT_CLIENT_SUFFIXES
    from aletheore.more_text_routes import _BY_SUFFIX

    route_only_suffixes = set(_BY_SUFFIX) - set(_LANGUAGES)
    assert route_only_suffixes <= set(_TEXT_CLIENT_SUFFIXES)
    assert '.pl' in route_only_suffixes  # Perl and Prolog are both dispatched there.


@pytest.mark.parametrize(('language', 'source', 'method'), [
    ('perl', "$ua->get('/api/users');", 'GET'),
    ('crystal', 'HTTP::Client.get("/api/users")', 'GET'),
    ('nim', 'client.getContent("/api/users")', 'GET'),
    ('julia', 'HTTP.get("/api/users")', 'GET'),
    ('r', 'httr::GET("/api/users")', 'GET'),
    ('haskell', 'import Network.HTTP.Simple\nrequest <- parseRequest "/api/users"\nhttpLBS request manager', 'GET'),
    ('haskell', 'post "/api/users"', 'POST'),
    ('ocaml', 'Cohttp_lwt_unix.Client.get (Uri.of_string "/api/users")', 'GET'),
    ('erlang', 'httpc:request(get, {"https://private.example/api/users", []}, [], [])', 'GET'),
    ('clojure', 'client/get "/api/users"', 'GET'),
    ('lua', 'http.request("/api/users")', 'GET'),
    ('zig', '.fetch(.{ .location = "/api/users" })', 'GET'),
    ('objc', '[[NSURLSession sharedSession] dataTaskWithURL:[NSURL URLWithString:@"/api/users"]];', 'GET'),
    ('pascal', "IdHTTP1.Get('/api/users')", 'GET'),
    ('ada', 'AWS.Client.Post("/api/users")', 'POST'),
    ('vb', 'client.GetAsync("/api/users")', 'GET'),
    ('vb', 'client.GetFromJsonAsync(Of User)("/api/users")', 'GET'),
    ('vb', 'client.PostAsJsonAsync("/api/users", user)', 'POST'),
    ('prolog', 'http_post("/api/users", Data, Reply, [])', 'POST'),
    ('prolog', 'http_open("/api/users", Stream, [])', 'GET'),
])
def test_route_adapter_language_literal_clients(language, source, method):
    calls = _text_http_calls(source.encode(), 'client.src', language)

    assert len(calls) == 1
    assert calls[0]['method'] == method
    assert calls[0]['path'] == '/api/users'
    assert calls[0]['confidence'] == 'inferred'
    assert 'private.example' not in str(calls)


def test_vb_httpclient_json_extensions_preserve_patch_method_and_path():
    calls = _text_http_calls(
        b'apiHttpClient.PatchAsJsonAsync("/api/users/1", user)', 'client.vb', 'vb')

    assert len(calls) == 1
    assert calls[0]['method'] == 'PATCH'
    assert calls[0]['path'] == '/api/users/1'


def test_haskell_http_client_requires_request_execution_and_reads_method_prefix():
    source = '''import Network.HTTP.Simple
unused <- parseRequest "/api/unused"
request <- parseRequest "POST /api/users"
response <- httpLBS request manager
inline <- httpLBS =<< parseRequest "GET /api/inline"
'''
    calls = _text_http_calls(source.encode(), 'client.hs', 'haskell')

    assert [(call['method'], call['path']) for call in calls] == [
        ('POST', '/api/users'), ('GET', '/api/inline')]


def test_haskell_request_construction_without_execution_is_not_reported():
    calls = _text_http_calls(
        b'import Network.HTTP.Simple\nrequest <- parseRequest "/api/users"',
        'client.hs', 'haskell')

    assert calls == []


@pytest.mark.parametrize(('language', 'source'), [
    ('perl', 'my $endpoint = "/api/users";\n$ua->get($endpoint);'),
    ('crystal', 'endpoint = "/api/users"\nHTTP::Client.get(endpoint)'),
    ('nim', 'let endpoint = "/api/users"\nclient.get(endpoint)'),
    ('julia', 'endpoint = "/api/users"\nHTTP.get(endpoint)'),
    ('r', 'endpoint <- "/api/users"\nhttr::GET(endpoint)'),
    ('haskell', 'endpoint = "/api/users"\nget endpoint'),
    ('ocaml', 'let endpoint = "/api/users"\nClient.get endpoint'),
    ('erlang', 'Endpoint = "/api/users",\nhttpc:request(get, {Endpoint, []}, [], []).'),
    ('clojure', '(def endpoint "/api/users")\n(client/get endpoint)'),
    ('lua', 'local endpoint = "/api/users"\nhttp.request(endpoint)'),
    ('objc', 'NSString *endpoint = @"/api/users";\n[[NSURLSession sharedSession] dataTaskWithURL:[NSURL URLWithString:endpoint]];'),
    ('pascal', 'endpoint := "/api/users";\nIdHTTP1.Get(endpoint);'),
    ('ada', 'Endpoint : constant String := "/api/users";\nAWS.Client.Get(Endpoint);'),
    ('vb', 'Dim endpoint As String = "/api/users"\nclient.GetAsync(endpoint)'),
    ('zig', 'const endpoint = "/api/users";\n.fetch(.{ .location = endpoint });'),
    ('prolog', 'Endpoint = "/api/users",\nhttp_post(Endpoint, Data, Reply, []).'),
])
def test_route_adapter_resolves_single_assignment_literal_urls(language, source):
    calls = _text_http_calls(source.encode(), 'client.src', language)

    assert len(calls) == 1
    assert calls[0]['path'] == '/api/users'


@pytest.mark.parametrize(('language', 'source'), [
    ('perl', 'my $endpoint = "/api/users/" . $userId;\n$ua->get($endpoint);'),
    ('crystal', 'endpoint = "/api/users/" + userId\nHTTP::Client.get(endpoint)'),
    ('nim', 'let endpoint = "/api/users/" & userId\nclient.get(endpoint)'),
    ('julia', 'endpoint = "/api/users/$userId"\nHTTP.get(endpoint)'),
    ('r', 'endpoint <- paste0("/api/users/", user_id)\nhttr::GET(endpoint)'),
    ('haskell', 'endpoint = "/api/users/" ++ userId\nget endpoint'),
    ('ocaml', 'let endpoint = "/api/users/" ^ userId\nClient.get endpoint'),
    ('erlang', 'Endpoint = "/api/users/" ++ UserId,\nhttpc:request(get, {Endpoint, []}, [], []).'),
    ('clojure', '(def endpoint (str "/api/users/" user-id))\n(client/get endpoint)'),
    ('lua', 'local endpoint = "/api/users/" .. user_id\nhttp.request(endpoint)'),
    ('zig', 'const endpoint = std.fmt.allocPrint(allocator, "/api/users/{s}", .{userId});\n.fetch(.{ .location = endpoint });'),
    ('objc', 'NSString *endpoint = [@"/api/users/" stringByAppendingString:userId];\nNSURL *url = [NSURL URLWithString:endpoint];\n[[NSURLSession sharedSession] dataTaskWithURL:url];'),
    ('pascal', "endpoint := '/api/users/' + userId;\nHTTP.Get(endpoint)"),
    ('ada', 'Endpoint : constant String := "/api/users/" & User_Id;\nAWS.Client.Get(Endpoint);'),
    ('vb', 'Dim endpoint As String = "/api/users/" & userId\nclient.GetAsync(endpoint)'),
    ('prolog', 'string_concat("/api/users/", UserId, Endpoint), http_post(Endpoint, Data, Reply, []).'),
])
def test_route_adapters_infer_dynamic_path_aliases(language, source):
    calls = _text_http_calls(source.encode(), 'client.src', language)

    assert len(calls) == 1
    assert calls[0]['path'] == '/api/users/{param}'
    assert calls[0]['confidence'] == 'inferred'


def test_objc_afnetworking_resolves_anchored_dynamic_url_alias():
    source = '''AFHTTPSessionManager *manager;
NSString *endpoint = [@"/api/users/" stringByAppendingString:userId];
[manager GET:endpoint parameters:nil headers:nil progress:nil success:nil failure:nil];'''
    calls = _text_http_calls(source.encode(), 'client.m', 'objc')

    assert len(calls) == 1
    assert calls[0]['method'] == 'GET'
    assert calls[0]['path'] == '/api/users/{param}'


@pytest.mark.parametrize(('language', 'source'), [
    ('perl', '$ua->get("/api/users/" . $userId);'),
    ('crystal', 'HTTP::Client.get("/api/users/" + userId)'),
    ('nim', 'client.get("/api/users/" & userId)'),
    ('julia', 'HTTP.get("/api/users/$userId")'),
    ('r', 'httr::GET(paste0("/api/users/", user_id))'),
    ('haskell', 'get ("/api/users/" ++ userId)'),
    ('ocaml', 'Client.get ("/api/users/" ^ userId)'),
    ('erlang', 'httpc:request(get, {"/api/users/" ++ UserId, []}, [], []).'),
    ('clojure', '(client/get (str "/api/users/" user-id))'),
    ('lua', 'http.request("/api/users/" .. user_id)'),
    ('zig', '.fetch(.{ .location = std.fmt.allocPrint(allocator, "/api/users/{s}", .{userId}) });'),
    ('objc', '[[NSURLSession sharedSession] dataTaskWithURL:[NSURL URLWithString:[@"/api/users/" stringByAppendingString:userId]]];'),
    ('pascal', "HTTP.Get('/api/users/' + userId)"),
    ('ada', 'AWS.Client.Get("/api/users/" & User_Id)'),
    ('vb', 'client.GetAsync("/api/users/" & userId)'),
    ('prolog', 'string_concat("/api/users/", UserId, Endpoint), http_post(Endpoint, Data, Reply, []).'),
])
def test_route_adapters_infer_dynamic_direct_url_expressions(language, source):
    calls = _text_http_calls(source.encode(), 'client.src', language)

    assert len(calls) == 1
    assert calls[0]['path'] == '/api/users/{param}'
    assert calls[0]['confidence'] == 'inferred'


@pytest.mark.parametrize(('language', 'source'), [
    ('perl', '$ua->get(runtime_endpoint);'),
    ('crystal', 'HTTP::Client.get(runtime_endpoint)'),
    ('nim', 'client.get(runtime_endpoint)'),
    ('julia', 'HTTP.get(runtime_endpoint)'),
    ('r', 'httr::GET(runtime_endpoint)'),
    ('haskell', 'get runtime_endpoint'),
    ('ocaml', 'Client.get runtime_endpoint'),
    ('erlang', 'httpc:request(get, {RuntimeEndpoint, []}, [], []).'),
    ('clojure', '(client/get runtime-endpoint)'),
    ('lua', 'http.request(runtime_endpoint)'),
    ('zig', '.fetch(.{ .location = runtime_endpoint });'),
    ('objc', '[[NSURLSession sharedSession] dataTaskWithURL:[NSURL URLWithString:runtime_endpoint]];'),
    ('pascal', 'IdHTTP1.Get(runtime_endpoint)'),
    ('ada', 'AWS.Client.Get(Runtime_Endpoint)'),
    ('vb', 'client.GetAsync(runtime_endpoint)'),
    ('prolog', 'http_post(RuntimeEndpoint, Data, Reply, []).'),
])
def test_route_adapters_preserve_dynamic_targets_as_unresolved(language, source):
    calls = _text_http_calls(source.encode(), 'client.src', language)

    assert len(calls) == 1
    assert calls[0]['reason'] == 'dynamic or unsupported URL'


def test_objc_urlrequest_data_task_uses_request_method_and_url():
    source = '''NSURL *url = [NSURL URLWithString:@"/api/users"];
NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url];
[request setHTTPMethod:@"POST"];
[[NSURLSession sharedSession] dataTaskWithRequest:request];'''
    calls = _text_http_calls(source.encode(), 'client.m', 'objc')
    assert len(calls) == 1
    assert calls[0]['method'] == 'POST'
    assert calls[0]['path'] == '/api/users'


def test_objc_urlrequest_runtime_method_stays_unresolved():
    source = '''NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:
    [NSURL URLWithString:@"/api/users"]];
[request setHTTPMethod:runtimeMethod];
[[NSURLSession sharedSession] dataTaskWithRequest:request];'''
    calls = _text_http_calls(source.encode(), 'client.m', 'objc')
    assert len(calls) == 1
    assert calls[0]['reason'] == 'dynamic or unsupported method'


def test_objc_request_and_url_tasks_in_one_file_keep_independent_methods():
    source = '''NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:
    [NSURL URLWithString:@"/api/users"]];
[request setHTTPMethod:@"POST"];
[[NSURLSession sharedSession] dataTaskWithRequest:request];
[[NSURLSession sharedSession] dataTaskWithURL:[NSURL URLWithString:@"/api/status"]];'''
    calls = _text_http_calls(source.encode(), 'client.m', 'objc')
    assert {(call['method'], call['path']) for call in calls} == {
        ('POST', '/api/users'), ('GET', '/api/status'),
    }


def test_objc_urlrequest_client_links_route_and_reports_dynamic_method(tmp_path):
    from aletheore.http_client_calls import map_http_clients
    (tmp_path / 'client.m').write_text('''NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:
    [NSURL URLWithString:@"/api/users"]];
[request setHTTPMethod:runtimeMethod];
[[NSURLSession sharedSession] dataTaskWithRequest:request];''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        {'method': 'POST', 'path': '/api/users', 'file': 'api.py', 'line': 1},
    ]})
    assert result['matches'] == []
    assert any(item['file'] == 'client.m' and item['reason'] == 'dynamic or unsupported method'
               for item in result['coverage']['unresolved_calls'])


def test_route_adapter_leaves_reassigned_url_variables_unresolved():
    source = 'endpoint = "/api/users"\nendpoint = read_config()\nclient.get(endpoint)'

    calls = _text_http_calls(source.encode(), 'client.src', 'crystal')
    assert len(calls) == 1
    assert calls[0]['reason'] == 'dynamic or unsupported URL'


def test_map_http_clients_reports_dynamic_text_adapter_targets(tmp_path):
    from aletheore.http_client_calls import map_http_clients
    (tmp_path / 'client.nim').write_text('client.get(runtime_endpoint)\n')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        {'method': 'GET', 'path': '/api/users', 'file': 'api.py', 'line': 1},
    ]})

    assert result['calls'] == []
    assert len(result['coverage']['unresolved_calls']) == 1
    assert result['coverage']['unresolved_calls'][0]['reason'] == 'dynamic or unsupported URL'


def test_route_adapter_uses_unique_repository_url_constant_across_languages(tmp_path):
    from aletheore.http_client_calls import map_http_clients
    (tmp_path / 'settings.py').write_text('API_BASE_URL = "/api/users"\n')
    (tmp_path / 'client.nim').write_text('client.get(API_BASE_URL)\n')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        {'method': 'GET', 'path': '/api/users', 'file': 'api.py', 'line': 1},
    ]})

    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users')]
    assert len(result['matches']) == 1
    assert result['calls'][0]['confidence'] == 'inferred'


def test_pl_files_collect_perl_and_prolog_clients_without_origin_leak(tmp_path):
    from aletheore.http_client_calls import map_http_clients

    (tmp_path / 'client.pl').write_text('''my $ua = LWP::UserAgent->new;
$ua->get("https://private.example/api/users");
http_post("/api/users", Data, Reply, []).
http_open("/api/users", Stream, []).
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        {'method': 'GET', 'path': '/api/users', 'file': 'server.py', 'line': 1},
        {'method': 'POST', 'path': '/api/users', 'file': 'server.py', 'line': 2},
    ]})

    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users'), ('POST', '/api/users')}
    assert len(result['matches']) == 3
    assert 'private.example' not in str(result)
