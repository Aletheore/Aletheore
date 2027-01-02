import pytest

import aletheore.http_client_calls as http_calls
from aletheore.http_client_calls import map_http_clients


def test_http_client_extractor_covers_every_scanner_source_extension():
    from aletheore.http_client_calls import _LANGUAGES
    from aletheore.http_client_calls import _TEXT_CLIENT_SUFFIXES
    from aletheore.scanner.graph import KNOWN_SOURCE_EXTENSIONS_WITHOUT_GRAMMAR, LANGUAGE_BY_EXTENSION

    assert set(_LANGUAGES) == set(LANGUAGE_BY_EXTENSION)
    assert set(LANGUAGE_BY_EXTENSION) | set(_TEXT_CLIENT_SUFFIXES) >= (
        set(LANGUAGE_BY_EXTENSION) | KNOWN_SOURCE_EXTENSIONS_WITHOUT_GRAMMAR)


def test_parent_scope_lookup_stops_at_the_configured_hop_limit(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(http_calls, '_MAX_UP', 3)
    outer = SimpleNamespace(type='class_declaration', parent=None)
    current = outer
    for _ in range(4):
        current = SimpleNamespace(type='block', parent=current)
    leaf = SimpleNamespace(type='call', parent=current)

    assert http_calls._parent_of_type(leaf, {'class_declaration'}) is None
    assert http_calls._parent_of_type(leaf, {'block'}) is current


def test_scala_scalaj_and_sttp_clients_resolve_static_requests(tmp_path):
    (tmp_path / 'client.scala').write_text('''import scalaj.http.Http
import sttp.client3._
val get = Http("/api/users/1").asString
val post = Http("/api/users").postForm(Seq("name" -> "A")).asString
val lookup = quickRequest.get(uri"/api/users/$userId").send(backend)
Unrelated.get(uri"/api/users/4").send(backend)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.scala', 1),
        ep('POST', '/api/users', 'api.scala', 2),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users/1'), ('POST', '/api/users'),
        ('GET', '/api/users/{param}')]
    assert [call['client'] for call in result['calls']] == [
        'Scala scalaj-http', 'Scala scalaj-http', 'Scala sttp']
    assert len(result['matches']) == 3
    assert 'Unrelated' not in str(result)


def test_scala_play_ws_and_akka_http_clients_resolve_executed_requests(tmp_path):
    (tmp_path / 'client.scala').write_text('''import play.api.libs.ws.WSClient
import akka.http.scaladsl.model.{HttpMethods, HttpRequest}
val ws: WSClient = injectedClient
val read = ws.url("/api/users").withHttpHeaders("Accept" -> "application/json").get()
val write = Http().singleRequest(HttpRequest(uri = "/api/users", method = HttpMethods.POST))
val unrelated = other.url("/api/users/3").get()
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users', 'api.scala', 1),
        ep('POST', '/api/users', 'api.scala', 2),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users'), ('POST', '/api/users')]
    assert [call['client'] for call in result['calls']] == ['Scala Play WS', 'Scala Akka HTTP']


def test_text_client_adapters_cover_supported_language_families(tmp_path):
    fixtures = {
        'client.pl': ("$ua->post('/api/users/1');", 'POST', '/api/users/1'),
        'client.cr': ('client.get("/api/users/2")', 'GET', '/api/users/2'),
        'client.nim': ('client.post("/api/users/3")', 'POST', '/api/users/3'),
        'client.jl': ('HTTP.put("/api/users/4")', 'PUT', '/api/users/4'),
        'client.r': ('httr::DELETE("/api/users/5")', 'DELETE', '/api/users/5'),
        'client.hs': ('import Network.HTTP.Simple\nrequest <- parseRequest "/api/users/6"\nhttpLBS request manager', 'GET', '/api/users/6'),
        'client.ml': ('Client.post "/api/users/7"', 'POST', '/api/users/7'),
        'client.erl': ('httpc:request(post, {"/api/users/8", [], []})', 'POST', '/api/users/8'),
        'client.clj': ('client/post "/api/users/9"', 'POST', '/api/users/9'),
        'client.lua': ('http.request("/api/users/10")', 'GET', '/api/users/10'),
        'client.zig': ('.fetch(.{ .location = "/api/users/11" })', 'GET', '/api/users/11'),
        'client.m': ('NSURL *url = [NSURL URLWithString:@"/api/users/12"]; [session dataTaskWithURL:url];', 'GET', '/api/users/12'),
        'client.pas': ('HTTP.Get("/api/users/13")', 'GET', '/api/users/13'),
        'client.adb': ('AWS.Client.Delete("/api/users/14")', 'DELETE', '/api/users/14'),
        'client.vb': ('client.PostAsync("/api/users/15")', 'POST', '/api/users/15'),
        'client-prolog.pl': ('http_post("/api/users/16", _, _)', 'POST', '/api/users/16'),
    }
    for filename, (source, _, _) in fixtures.items():
        (tmp_path / filename).write_text(source)
    (tmp_path / 'unrelated.m').write_text('NSURL *url = [NSURL URLWithString:@"/not-an-http-call"];')
    endpoints = {'checked': True, 'endpoints': [
        ep(method, path, 'routes.py', index) for index, (_, method, path) in enumerate(fixtures.values(), 1)
    ]}
    result = map_http_clients(tmp_path, endpoints)
    assert {(call['file'], call['method'], call['path']) for call in result['calls']} == {
        (filename, method, path) for filename, (_, method, path) in fixtures.items()
    }


def test_dart_http_adapters_cover_package_http_dio_and_dart_io(tmp_path):
    (tmp_path / 'client.dart').write_text('''import 'package:http/http.dart' as http;
import 'package:dio/dio.dart';
import 'dart:io';
final dio = Dio();
final ioClient = HttpClient();
Future<void> load(String id) async {
  await http.get(Uri.parse('/api/users/$id'));
  await dio.post('/api/users/2');
  final request = await ioClient.openUrl('PUT', Uri.parse('/api/users/3'));
  await request.close();
  unrelated.get('/api/users/4');
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.dart', 1),
        ep('POST', '/api/users/{id}', 'api.dart', 2),
        ep('PUT', '/api/users/{id}', 'api.dart', 3),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users/{param}'), ('POST', '/api/users/2'), ('PUT', '/api/users/3')]
    assert len(result['matches']) == 3
    assert all(call['source'] == 'text-client-adapter' for call in result['calls'])
    assert 'unrelated' not in str(result['calls'])


def test_dart_client_resolves_only_unique_checked_in_environment_base(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=https://private.example/api\n')
    (tmp_path / 'client.dart').write_text('''import 'package:dio/dio.dart';
import 'dart:io';
final dio = Dio();
final ioClient = HttpClient();
Future<void> load(String id) async {
  await dio.get(Platform.environment['API_BASE_URL']! + '/users/$id');
  await ioClient.getUrl(Uri.parse(Platform.environment['UNKNOWN_API_URL']! + '/health'));
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.dart', 1),
        ep('GET', '/health', 'api.dart', 2),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users/{param}')]
    assert len(result['matches']) == 1
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_dart_dio_base_options_and_ordered_base_url_updates_compose_paths(tmp_path):
    (tmp_path / 'client.dart').write_text('''import 'package:dio/dio.dart';
final dio = Dio(BaseOptions(baseUrl: 'https://private.example/api'));
final dynamicDio = Dio(BaseOptions(baseUrl: loadBaseUrl()));
Future<void> load() async {
  await dio.get('/users/1');
  dio.options.baseUrl = 'https://other.example/v2';
  await dio.post('/users/2');
  await dynamicDio.get('/users/3');
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.dart', 1),
        ep('POST', '/v2/users/{id}', 'api.dart', 2),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users/1'), ('POST', '/v2/users/2')]
    assert len(result['matches']) == 2
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL']
    assert 'private.example' not in str(result)
    assert 'other.example' not in str(result)


def test_elixir_http_client_modules_and_aliases_resolve_static_requests(tmp_path):
    (tmp_path / 'client.ex').write_text('''alias Req, as: API
API.get("/api/users/#{id}")
HTTPoison.post("/api/users/2")
Tesla.request(method: :delete, url: "/api/users/3")
Unrelated.get("/api/users/4")
API.get(runtime_url)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.ex', 1),
        ep('POST', '/api/users/{id}', 'api.ex', 2),
        ep('DELETE', '/api/users/{id}', 'api.ex', 3),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users/{param}'), ('POST', '/api/users/2'),
        ('DELETE', '/api/users/3')]
    assert [call['client'] for call in result['calls']] == [
        'Elixir Req', 'Elixir HTTPoison', 'Elixir Tesla']
    assert len(result['matches']) == 3
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL']
    assert 'Unrelated' not in str(result)


@pytest.mark.parametrize(('suffix', 'source'), [
    ('.js', 'const endpoint = "/api/users/" + userId;'),
    ('.ts', 'const endpoint = "/api/users/" + userId;'),
    ('.py', 'endpoint = "/api/users/" + user_id'),
    ('.go', 'endpoint := "/api/users/" + userID'),
    ('.rb', 'endpoint = "/api/users/" + user_id'),
    ('.rs', 'let endpoint = "/api/users/" + user_id;'),
    ('.php', '<?php $endpoint = "/api/users/" . $userId;'),
    ('.cs', 'var endpoint = "/api/users/" + userId;'),
    ('.java', 'String endpoint = "/api/users/" + userId;'),
    ('.kt', 'val endpoint = "/api/users/" + userId'),
    ('.swift', 'let endpoint = "/api/users/" + userId'),
    ('.c', 'const char *endpoint = "/api/users/" + user_id;'),
    ('.cpp', 'auto endpoint = "/api/users/" + user_id;'),
])
def test_dynamic_string_concatenation_preserves_static_path_prefix(suffix, source):
    from tree_sitter import Parser
    from aletheore.http_client_calls import _LANGUAGES, _resolve_url

    data = source.encode()
    tree = Parser(_LANGUAGES[suffix][1]).parse(data)
    pending, expression = [tree.root_node], None
    while pending:
        node = pending.pop()
        if node.type in {'binary_expression', 'binary_operator', 'binary', 'additive_expression'}:
            expression = node
            break
        pending.extend(reversed(node.named_children))

    assert expression is not None
    assert _resolve_url(expression, data, {}) == ('/api/users/{param}', True)


def test_cpp_httplib_clients_are_matched_without_treating_servers_as_clients(tmp_path):
    (tmp_path / 'client.cpp').write_text('''#include <httplib.h>
httplib::Client client("https://private.example");
httplib::Server server;
void run() {
  client.Get("/api/users/7");
  client.Get(R"url(/api/users/9)url");
  server.Get("/api/users/8", handler);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert len(result['calls']) == 2
    assert all(call['client'] == 'client.Get' for call in result['calls'])
    assert len(result['matches']) == 2
    assert all(match['call_file'] == 'client.cpp' and match['confidence'] == 'inferred' for match in result['matches'])
    assert 'private.example' not in str(result)


def test_cpp_httplib_smart_pointer_and_reference_aliases_are_clients(tmp_path):
    (tmp_path / 'client.cpp').write_text('''#include <httplib.h>
#include <memory>
void run() {
  auto owned = std::make_unique<httplib::Client>("https://private.example");
  auto& inferred_alias = *owned;
  httplib::Client& typed_alias = *owned;
  inferred_alias.Get("/api/users/11");
  typed_alias.Post("/api/users/12");
  httplib::Server server;
  server.Get("/api/users/13", handler);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
        ep('POST', '/api/users/{id}', 'api.py', 2),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users/11'), ('POST', '/api/users/12')]
    assert len(result['matches']) == 2
    assert all(match['confidence'] == 'inferred' for match in result['matches'])
    assert 'private.example' not in str(result)


def test_cpr_namespace_http_calls_are_matched(tmp_path):
    (tmp_path / 'client.cpp').write_text('''#include <cpr/cpr.h>
void load() {
  cpr::Get(cpr::Url{"https://private.example/api/users/7"});
  cpr::Post(cpr::Url{R"url(/api/users)url"}, cpr::Body{"body"});
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert all(link['confidence'] == 'inferred' for link in result['matches'])
    assert 'private.example' not in str(result)


def test_okhttp_executed_builder_calls_match_direct_and_named_requests(tmp_path):
    (tmp_path / 'Client.java').write_text('''import okhttp3.*;
class Client {
  void load() {
    OkHttpClient client = new OkHttpClient();
    client.newCall(new Request.Builder().url("https://private.example/api/users/7").get().build()).execute();
    Request request = new Request.Builder().url("/api/users/8").delete().build();
    client.newCall(request).enqueue(callback);
    client.newCall(new Request.Builder().url(url).get().build()).execute();
    client.newCall(new Request.Builder().url("/api/users/9").method(method, body).build()).execute();
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('DELETE', '/api/users/{id}', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('DELETE', '/api/users/8'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('DELETE', '/api/users/{id}'),
    }
    assert {link['confidence'] for link in result['matches']} == {'matched'}
    assert {item['reason'] for item in result['coverage']['unresolved_calls']} == {
        'dynamic or unsupported URL', 'dynamic or unsupported method',
    }
    assert 'private.example' not in str(result)


def test_apache_httpclient_executes_literal_request_objects(tmp_path):
    (tmp_path / 'Client.java').write_text('''import org.apache.hc.client5.http.classic.CloseableHttpClient;
import org.apache.hc.client5.http.classic.methods.HttpGet;
class Client {
  CloseableHttpClient client;
  void load() throws Exception {
    client.execute(new HttpGet("https://private.example/api/users/7"));
    client.execute(new HttpGet(dynamicUrl));
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_java_http_url_connection_matches_request_method_and_url_once(tmp_path):
    (tmp_path / 'Client.java').write_text('''import java.net.HttpURLConnection;
import java.net.URL;
class Client {
  void load() throws Exception {
    URL target = new URL("https://private.example/api/users/27");
    HttpURLConnection connection = (HttpURLConnection) target.openConnection();
    connection.setRequestMethod("POST");
    connection.getResponseCode();
    connection.getInputStream();
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('POST', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('POST', '/api/users/27')]
    assert len(result['matches']) == 1
    assert 'private.example' not in str(result)


def test_java_http_url_connection_dynamic_method_or_url_stays_unresolved(tmp_path):
    (tmp_path / 'Client.java').write_text('''import java.net.HttpURLConnection;
import java.net.URL;
class Client {
  void load(String runtimeUrl, String runtimeMethod) throws Exception {
    HttpURLConnection connection = (HttpURLConnection) new URL(runtimeUrl).openConnection();
    connection.setRequestMethod(runtimeMethod);
    connection.getInputStream();
    HttpURLConnection other = (HttpURLConnection) new URL(runtimeUrl).openConnection();
    other.getInputStream();
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert {item['reason'] for item in result['coverage']['unresolved_calls']} == {
        'dynamic or unsupported method', 'dynamic or unsupported URL',
    }


def test_spring_webclient_and_restclient_compose_configured_base_urls(tmp_path):
    (tmp_path / 'Client.java').write_text('''import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.client.RestClient;
class Client {
  WebClient reactive = WebClient.builder().baseUrl("/api").build();
  RestClient sync = RestClient.create("https://private.example/api");
  void load() {
    reactive.get().uri("/users/7").retrieve();
    sync.get().uri("/users/8").retrieve();
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('GET', '/api/users/8'),
    }
    assert len(result['matches']) == 2
    assert 'private.example' not in str(result)


def test_spring_webclient_runtime_base_keeps_relative_call_unresolved(tmp_path):
    (tmp_path / 'Client.java').write_text('''import org.springframework.web.reactive.function.client.WebClient;
class Client {
  WebClient api = WebClient.builder().baseUrl(loadRuntimeUrl()).build();
  void load() { api.get().uri("users").retrieve(); }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL',
    ]


def test_spring_resttemplate_builder_root_uri_composes_relative_calls(tmp_path):
    (tmp_path / 'Client.java').write_text('''import org.springframework.web.client.RestTemplate;
import org.springframework.boot.web.client.RestTemplateBuilder;
class Client {
  RestTemplate api = new RestTemplateBuilder().rootUri("/api").build();
  void load() { api.getForObject("/users/7", String.class); }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/users/7'),
    ]
    assert len(result['matches']) == 1


def test_spring_resttemplate_runtime_root_uri_keeps_relative_call_unresolved(tmp_path):
    (tmp_path / 'Client.java').write_text('''import org.springframework.web.client.RestTemplate;
import org.springframework.boot.web.client.RestTemplateBuilder;
class Client {
  RestTemplate api = new RestTemplateBuilder().rootUri(loadRuntimeUrl()).build();
  void load() { api.getForObject("/users", String.class); }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL',
    ]


def test_ruby_httpx_direct_and_configured_fluent_calls_match_routes(tmp_path):
    (tmp_path/'client.rb').write_text('''require "httpx"
HTTPX.get("https://private.example/api/users/7")
HTTPX.post("/api/users")
HTTPX.with(timeout: 5).delete("/api/users/7")
HTTPX.request(:put, "/api/users/8")
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[
        ep('GET','/api/users/{id}','api.py',1), ep('POST','/api/users','api.py',2),
        ep('DELETE','/api/users/{id}','api.py',3), ep('PUT','/api/users/{id}','api.py',4),
    ]})
    assert {(call['method'],call['path']) for call in result['calls']} == {
        ('GET','/api/users/7'), ('POST','/api/users'), ('DELETE','/api/users/7'), ('PUT','/api/users/8')}
    assert len(result['matches']) == 4
    assert 'private.example' not in str(result)


def test_ruby_httpx_requires_import_and_keeps_configured_base_ambiguous(tmp_path):
    (tmp_path/'unimported.rb').write_text('HTTPX.get("/users")')
    (tmp_path/'configured.rb').write_text('''require 'httpx'
HTTPX.with(base_uri: runtime_uri).get('/users')
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users','api.py',1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']


def test_ruby_httparty_class_and_included_module_calls_match_routes(tmp_path):
    (tmp_path / 'client.rb').write_text('''require 'httparty'
class UsersClient
  include HTTParty
  def load
    get('/api/users/7')
    HTTParty.post('https://private.example/api/users')
  end
end
def unrelated
  get('/api/users/8')
end
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert 'private.example' not in str(result)


def test_ruby_faraday_instance_composes_checked_in_base_url(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=https://private.example/api\n')
    (tmp_path / 'client.rb').write_text('''require 'faraday'
client = Faraday.new(url: ENV.fetch('API_BASE_URL'))
client.get('/users/7')
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]
    assert len(result['matches']) == 1
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)


def test_ruby_faraday_runtime_base_keeps_relative_call_unresolved(tmp_path):
    (tmp_path / 'client.rb').write_text('''require 'faraday'
client = Faraday.new(url: load_runtime_url)
client.get('/users')
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL',
    ]


def test_csharp_flurl_literal_url_extensions_match_routes(tmp_path):
    (tmp_path / 'Client.cs').write_text('''using Flurl.Http;
class Client {
  async Task Load(string dynamicUrl) {
    await "https://private.example/api/users/7".GetAsync();
    await "/api/users".PostJsonAsync(new { name = "Ada" });
    await dynamicUrl.GetAsync();
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_python_tornado_fetch_resolves_imported_and_module_clients(tmp_path):
    (tmp_path / 'client.py').write_text('''from tornado.httpclient import AsyncHTTPClient as Client
import tornado.httpclient as hc

async def load(dynamic_url):
    client = Client()
    await client.fetch("https://private.example/api/users/7")
    await client.fetch("/api/users", method="POST")
    other = hc.AsyncHTTPClient()
    await other.fetch(dynamic_url)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_javascript_got_ky_and_superagent_imports_match_routes(tmp_path):
    (tmp_path / 'client.ts').write_text('''import got from 'got';
import * as kyClient from 'ky';
const superagent = require('superagent');

async function load(dynamicUrl: string) {
  await got.get('https://private.example/api/users/7');
  await kyClient.post('/api/users');
  await superagent.del('/api/users/7');
  await got.get(dynamicUrl);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2), ep('DELETE', '/api/users/{id}', 'api.py', 3),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'), ('DELETE', '/api/users/7'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'), ('DELETE', '/api/users/{id}'),
    }
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_javascript_ky_and_got_instances_resolve_static_prefix_urls(tmp_path):
    (tmp_path / 'client.ts').write_text('''import ky from 'ky';
import got from 'got';
const api = ky.create({ prefixUrl: '/api' });
const service = got.extend({ prefixUrl: '/api' });
api.get('users/7');
service.post('users');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert all(call['confidence'] == 'inferred' for call in result['calls'])


def test_javascript_superagent_agent_instances_match_routes(tmp_path):
    (tmp_path / 'client.ts').write_text('''import request from 'superagent';
const api = request.agent();
api.get('/api/users/9');
api.post(dynamicUrl);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/9')]
    assert len(result['matches']) == 1
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']


def test_javascript_ky_spread_configuration_keeps_relative_call_unresolved(tmp_path):
    (tmp_path / 'client.ts').write_text('''import ky from 'ky';
const api = ky.create({ prefixUrl: '/api', ...runtimeOptions });
api.get('users');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'URL is not root-relative',
    ]


def test_javascript_wretch_fluent_calls_and_url_builders_match_routes(tmp_path):
    (tmp_path/'client.ts').write_text('''import wretch from 'wretch';
import request from 'wretch';
wretch('https://private.example/api/users/7').get().json();
const api = request().url('/api');
api.post({ name: 'Ada' }).json();
request('/api/users/8').delete();
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[
        ep('GET','/api/users/{id}','api.py',1),
        ep('POST','/api','api.py',2),
        ep('DELETE','/api/users/{id}','api.py',3),
    ]})
    assert {(call['method'],call['path']) for call in result['calls']} == {
        ('GET','/api/users/7'), ('POST','/api'), ('DELETE','/api/users/8')}
    assert {(link['method'],link['endpoint_path']) for link in result['matches']} == {
        ('GET','/api/users/{id}'), ('POST','/api'), ('DELETE','/api/users/{id}')}
    assert 'private.example' not in str(result)


def test_javascript_unrelated_url_builder_is_not_mistaken_for_wretch(tmp_path):
    (tmp_path/'client.js').write_text('''const custom = { url(path) { return { get() { return path; } }; };
custom.url('/users').get();
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users','api.py',1)]})
    assert result['calls'] == []
    assert result['coverage']['unresolved_calls'] == []


def test_javascript_wretch_dynamic_target_stays_unresolved(tmp_path):
    (tmp_path/'client.js').write_text('''import wretch from 'wretch';
wretch(loadApiUrl()).get().json();
const api = wretch().url(configuredUrl);
api.post({});
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL', 'dynamic or unsupported URL']


def test_javascript_ofetch_direct_and_configured_instances_match_routes(tmp_path):
    (tmp_path / 'client.ts').write_text('''import { ofetch as request } from 'ofetch';
const api = request.create({ baseURL: '/api' });
request('/api/users/8');
api('/users/7');
api('/users', { method: 'POST' });
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/8'), ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 3
    assert all(call['confidence'] == 'inferred' for call in result['calls'])


def test_javascript_ofetch_dynamic_base_remains_unresolved(tmp_path):
    (tmp_path / 'client.ts').write_text('''import { ofetch } from 'ofetch';
const api = ofetch.create({ baseURL: loadBaseUrl() });
api('/users');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL',
    ]


def test_javascript_fetch_polyfill_import_aliases_match_routes(tmp_path):
    (tmp_path / 'client.ts').write_text('''import nodeFetch from 'node-fetch';
import { fetch as crossFetch } from 'cross-fetch';
nodeFetch('/api/users/7');
crossFetch('/api/users', { method: 'POST' });
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 2
    assert all(call['confidence'] == 'inferred' for call in result['calls'])


def test_javascript_fetch_polyfill_dynamic_target_stays_unresolved(tmp_path):
    (tmp_path / 'client.js').write_text('''const fetcher = require('isomorphic-fetch');
fetcher(runtimeUrl);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL',
    ]


def test_javascript_computed_environment_key_resolves_with_crlf_line_endings(tmp_path):
    (tmp_path / '.env.example').write_bytes(b'VITE_API_BASE_URL=https://private.example/api\r\n')
    (tmp_path / 'client.ts').write_bytes(
        b"const envKey = 'VITE_API_BASE_URL';\r\nfetch(`${import.meta.env[envKey]}/users/7`);\r\n")
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]


def test_javascript_computed_environment_key_resolves_unique_literal_key(tmp_path):
    (tmp_path / '.env.example').write_text('VITE_API_BASE_URL=https://private.example/api\n')
    (tmp_path / 'client.ts').write_text('''const envKey = 'VITE_API_BASE_URL';
fetch(`${import.meta.env[envKey]}/users/7`);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]
    assert len(result['matches']) == 1
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)


def test_javascript_import_meta_environment_property_uses_example_setting(tmp_path):
    (tmp_path / '.env.example').write_text('VITE_API_BASE_URL=/api\n')
    (tmp_path / 'client.ts').write_text('fetch(`${import.meta.env.VITE_API_BASE_URL}/users`);\n')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users')]


def test_javascript_environment_alias_and_destructuring_work_with_crlf_line_endings(tmp_path):
    (tmp_path / '.env.example').write_bytes(b'VITE_API_BASE_URL=https://private.example/api\r\nAPI_ORIGIN=https://service.example/service\r\n')
    (tmp_path / 'client.ts').write_bytes(
        b"const env = import.meta.env;\r\nfetch(`${env.VITE_API_BASE_URL}/users/2`);\r\n"
        b"const { API_ORIGIN: SERVICE_BASE } = process.env;\r\nfetch(`${SERVICE_BASE}/health`);\r\n")
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('GET', '/service/health', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/2'), ('GET', '/service/health')}


def test_javascript_environment_alias_and_destructuring_use_example_settings(tmp_path):
    (tmp_path / '.env.example').write_text('VITE_API_BASE_URL=https://private.example/api\nAPI_ORIGIN=https://service.example/service\n')
    (tmp_path / 'client.ts').write_text('''import axios from 'axios';
const env = import.meta.env;
const envKey = 'VITE_API_BASE_URL';
const api = axios.create({ baseURL: env.VITE_API_BASE_URL });
api.get('users');
fetch(`${env.VITE_API_BASE_URL}/users/2`);
fetch(`${env[envKey]}/users/3`);
const { API_ORIGIN: SERVICE_BASE } = process.env;
fetch(`${SERVICE_BASE}/health`);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users', 'api.py', 1), ep('GET', '/api/users/{id}', 'api.py', 2),
        ep('GET', '/service/health', 'api.py', 3),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users'), ('GET', '/api/users/2'), ('GET', '/api/users/3'), ('GET', '/service/health'),
    }
    assert len(result['matches']) == 4
    assert 'private.example' not in str(result)
    assert 'service.example' not in str(result)


def test_javascript_reassigned_or_dynamic_environment_aliases_remain_unresolved(tmp_path):
    (tmp_path / '.env.example').write_text('VITE_API_BASE_URL=/api\n')
    (tmp_path / 'client.ts').write_text('''let env = import.meta.env;
env = loadRuntimeConfig();
fetch(`${env.VITE_API_BASE_URL}/users`);
const runtime = import.meta.env;
const envKey = chooseKey();
fetch(`${runtime[envKey]}/users`);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert len(result['coverage']['unresolved_calls']) == 2


def test_javascript_runtime_computed_environment_key_stays_unresolved(tmp_path):
    (tmp_path / '.env.example').write_text('VITE_API_BASE_URL=/api\n')
    (tmp_path / 'client.ts').write_text('''const envKey = chooseKey();
fetch(`${import.meta.env[envKey]}/users`);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL',
    ]


def test_axios_base_url_resolves_through_local_config_object_and_key_accessor(tmp_path):
    (tmp_path / 'config.yaml').write_text('apiBaseUrl: "https://private.example/api"\n')
    (tmp_path / 'client.ts').write_text('''import axios from 'axios';
const config = { baseURL: settings.getString('apiBaseUrl') };
const api = axios.create(config);
api.get('/users/7');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)


def test_rust_surf_and_isahc_direct_verbs_match_routes(tmp_path):
    (tmp_path / 'client.rs').write_text('''async fn load(dynamic_url: &str) {
    surf::get("https://private.example/api/users/7").await;
    isahc::post_async("/api/users").await;
    surf::delete(dynamic_url).await;
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_undici_request_resolves_named_and_namespace_imports(tmp_path):
    (tmp_path / 'client.js').write_text('''import { request as send } from 'undici';
import * as undici from 'undici';
async function load(dynamicUrl) {
  await send('/api/users', { method: 'POST' });
  await undici.request('https://private.example/api/users/7');
  await undici.request(dynamicUrl);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_dotnet_httpclient_factory_and_webclient_match_routes(tmp_path):
    (tmp_path / 'Client.cs').write_text('''using System.Net;
using System.Net.Http;
class Api {
  async Task Load(IHttpClientFactory factory, WebClient legacy) {
    var client = factory.CreateClient();
    await client.GetAsync("https://private.example/api/users/7");
    legacy.DownloadString("/api/users/8");
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('GET', '/api/users/8'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_dotnet_named_httpclient_factory_resolves_configured_base_address(tmp_path):
    (tmp_path / 'appsettings.json').write_text('{"API_BASE_URL":"https://private.example/api/"}')
    (tmp_path / 'Client.cs').write_text('''using System.Net.Http;
using System;
services.AddHttpClient("catalog", client =>
    client.BaseAddress = new Uri(configuration["API_BASE_URL"]));
class Api {
  async Task Load(IHttpClientFactory factory) {
    var client = factory.CreateClient("catalog");
    await client.GetAsync("users/61");
    await client.GetAsync(dynamicPath);
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/61')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [
        ('GET', '/api/users/{id}')]
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)
    assert any(item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_dotnet_unnamed_httpclient_factory_lambda_resolves_configured_base_address(tmp_path):
    (tmp_path / 'Client.cs').write_text('''using System.Net.Http;
using System;
services.AddHttpClient(c => c.BaseAddress = new Uri("https://api.example.test/v1/"));
class Api {
  async Task Load(IHttpClientFactory factory) {
    var client = factory.CreateClient();
    await client.GetAsync("users/61");
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/v1/users/61')]


def test_dotnet_named_httpclient_with_unknown_base_stays_unresolved(tmp_path):
    (tmp_path / 'Client.cs').write_text('''using System.Net.Http;
using System;
services.AddHttpClient("catalog", client => client.BaseAddress = new Uri(runtimeBase));
class Api {
  async Task Load(IHttpClientFactory factory) {
    var client = factory.CreateClient("catalog");
    await client.GetAsync("users");
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert any(item['file'] == 'Client.cs' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_refit_declarative_interface_calls_match_routes(tmp_path):
    (tmp_path / 'UsersApi.cs').write_text('''using Refit;
using System.Threading.Tasks;
public interface IUsersApi {
  [Get("/api/users/{id}")]
  Task<User> GetUser(int id);
  [Post(url: "api/users")]
  Task<User> CreateUser(User user);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
        ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }


def test_restease_declarative_interface_calls_match_routes(tmp_path):
    (tmp_path / 'AccountsApi.cs').write_text('''using RestEase;
using System.Threading.Tasks;
public interface IAccountsApi {
  [Get("/api/accounts/{id}")]
  Task<Account> GetAccount(int id);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/accounts/{id}', 'api.py', 1),
    ]})
    assert [(call['client'], call['method'], call['path']) for call in result['calls']] == [
        ('RestEase.Get', 'GET', '/api/accounts/{id}'),
    ]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [
        ('GET', '/api/accounts/{id}'),
    ]


def test_java_jdk_httpclient_sends_built_request_to_matching_route(tmp_path):
    (tmp_path / 'Client.java').write_text('''import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
class Client {
  void load(HttpClient client) throws Exception {
    HttpRequest request = HttpRequest.newBuilder(URI.create("https://private.example/api/users/7"))
        .GET().build();
    client.send(request, HttpResponse.BodyHandlers.ofString());
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_java_jdk_httpclient_resolves_uri_set_after_builder_creation(tmp_path):
    (tmp_path / 'Client.java').write_text('''import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
class Client {
  void load(HttpClient client) {
    HttpRequest request = HttpRequest.newBuilder()
        .uri(URI.create("https://private.example/api/users/8"))
        .DELETE().build();
    client.sendAsync(request, null);
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('DELETE', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('DELETE', '/api/users/8'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('DELETE', '/api/users/{id}'),
    }


def test_python_client_resolves_literal_urls_from_structured_repo_config(tmp_path):
    (tmp_path / 'settings.yaml').write_text('''service:
  apiBaseUrl: "https://private.example/api"
''')
    (tmp_path / 'client.py').write_text('''import httpx
httpx.get(settings["apiBaseUrl"] + "/users/7")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)


def test_ambiguous_structured_config_urls_stay_unresolved(tmp_path):
    (tmp_path / 'one.json').write_text('{"API_BASE_URL": "https://one.example/api"}')
    (tmp_path / 'two.json').write_text('{"API_BASE_URL": "https://two.example/api"}')
    (tmp_path / 'client.py').write_text('''import requests
requests.get(settings["API_BASE_URL"] + "/users")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'one.example' not in str(result) and 'two.example' not in str(result)


def test_python_urljoin_resolves_example_environment_base_and_dynamic_path(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=https://private.example/api/\n')
    (tmp_path / 'client.py').write_text('''import os
from urllib.parse import urljoin as resolve_url
import requests
requests.get(resolve_url(os.getenv("API_BASE_URL"), f"users/{user_id}"))
requests.get(resolve_url("https://private.example/api", "health"))
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
        ep('GET', '/health', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/{param}'), ('GET', '/health'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('GET', '/health'),
    }
    assert 'private.example' not in str(result)


def test_python_fstring_resolves_config_base_and_keeps_dynamic_path_parameter(tmp_path):
    (tmp_path / 'config.json').write_text('{"API_BASE_URL": "/api"}')
    (tmp_path / 'client.py').write_text('''import requests
requests.get(f"{settings['API_BASE_URL']}/users/{user_id}")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/{param}')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]
    assert result['calls'][0]['confidence'] == 'inferred'


def test_csharp_interpolated_url_resolves_config_base_and_dynamic_path(tmp_path):
    (tmp_path / 'config.json').write_text('{"API_BASE_URL": "/api"}')
    (tmp_path / 'Client.cs').write_text('''using System.Net.Http;
class Api {
  HttpClient client;
  async Task Load(int id) {
    await client.GetAsync($"{settings["API_BASE_URL"]}/users/{id}");
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/{param}')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]
    assert result['calls'][0]['confidence'] == 'inferred'


def test_ruby_interpolated_urls_resolve_known_base_and_dynamic_segment(tmp_path):
    (tmp_path / 'config.json').write_text('{"API_BASE_URL": "/api"}')
    (tmp_path / 'client.rb').write_text('''require 'rest-client'
RestClient.get("#{settings.apiBaseUrl}/users/#{user_id}")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/{param}')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]


def test_swift_interpolated_alamofire_url_resolves_known_config_base(tmp_path):
    (tmp_path / 'config.json').write_text('{"API_BASE_URL": "/api"}')
    (tmp_path / 'client.swift').write_text('''import Alamofire
func load(id: Int) {
  AF.request("\\(settings.apiBaseUrl)/users/\\(id)")
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/{param}')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]


def test_kotlin_string_template_resolves_known_config_base_and_dynamic_path(tmp_path):
    (tmp_path / 'config.json').write_text('{"API_BASE_URL": "/api"}')
    (tmp_path / 'Client.kt').write_text('''import io.ktor.client.*
import io.ktor.client.request.*
class Client(private val client: HttpClient) {
  suspend fun load(id: Int) {
    client.get("${settings.apiBaseUrl}/users/$id")
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/{param}')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]


def test_ktor_lambda_urls_and_request_method_match_routes(tmp_path):
    (tmp_path / 'Client.kt').write_text('''import io.ktor.client.*
import io.ktor.client.request.*
class Client(private val client: HttpClient) {
  suspend fun load() {
    client.get { url("https://private.example/api/users/7") }
    client.request {
      url("/api/users/8")
      method = HttpMethod.Delete
    }
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
        ep('DELETE', '/api/users/{id}', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('DELETE', '/api/users/8'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('DELETE', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_ktor_default_request_uses_checked_in_base_url_configuration(tmp_path):
    (tmp_path / 'application.yml').write_text('service:\n  apiBaseUrl: "https://private.example/api/"\n')
    (tmp_path / 'Client.kt').write_text('''import io.ktor.client.*
import io.ktor.client.plugins.*
import io.ktor.client.request.*
val client = HttpClient(CIO) {
    defaultRequest { url(settings["apiBaseUrl"]) }
}
suspend fun load(path: String) {
    client.get("users/71")
    client.get(path)
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/71')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [
        ('GET', '/api/users/{id}')]
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)
    assert any(item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_ktor_default_request_with_runtime_base_keeps_relative_urls_unresolved(tmp_path):
    (tmp_path / 'Client.kt').write_text('''import io.ktor.client.*
import io.ktor.client.plugins.*
val client = HttpClient(CIO) {
    defaultRequest { url(runtimeBase) }
}
fun load() { client.get("users") }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert any(item['file'] == 'Client.kt' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_ktor_url_builder_encoded_path_matches_route(tmp_path):
    (tmp_path / 'Client.kt').write_text('''import io.ktor.client.*
import io.ktor.client.request.*
class Client(private val client: HttpClient) {
  suspend fun load(id: Int) {
    client.get {
      url {
        protocol = URLProtocol.HTTPS
        host = "private.example"
        encodedPath = "/api/users/$id"
      }
    }
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/{param}')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users/{id}')]
    assert 'private.example' not in str(result)


def test_go_configuration_accessor_resolves_structured_url_setting(tmp_path):
    (tmp_path / 'application.yaml').write_text('apiBaseUrl: "https://private.example/api"\n')
    (tmp_path / 'client.go').write_text('''package client
import "net/http"
func load() { http.Get(viper.GetString("apiBaseUrl") + "/users") }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [('GET', '/api/users')]
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)


def test_kotlin_okhttp_executed_builder_calls_match_and_report_dynamic_url(tmp_path):
    (tmp_path / 'Client.kt').write_text('''import okhttp3.*
fun load() {
  val client = OkHttpClient()
  client.newCall(Request.Builder().url("https://private.example/api/users/7").get().build()).execute()
  val request = Request.Builder().url("/api/users/8").delete().build()
  client.newCall(request).enqueue(callback)
  client.newCall(Request.Builder().url(dynamicUrl).get().build()).execute()
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('DELETE', '/api/users/{id}', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('DELETE', '/api/users/8'),
    }
    assert {link['method'] for link in result['matches']} == {'GET', 'DELETE'}
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'private.example' not in str(result)


def test_swift_alamofire_calls_match_routes_and_report_dynamic_methods(tmp_path):
    (tmp_path / 'Client.swift').write_text('''import Alamofire
func load(method: HTTPMethod) {
  AF.request("https://private.example/api/users/7")
  AF.request("/api/users/8", method: .post)
  AF.get("/api/users/9")
  Session.default.request("/api/users/10", method: .delete)
  AF.request("/api/users/11", method: method)
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users/{id}', 'api.py', 2),
        ep('DELETE', '/api/users/{id}', 'api.py', 3),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users/8'), ('GET', '/api/users/9'), ('DELETE', '/api/users/10'),
    }
    assert {link['method'] for link in result['matches']} == {'GET', 'POST', 'DELETE'}
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported method']
    assert 'private.example' not in str(result)


def ep(method, path, file, line):
    return {'method': method, 'path': path, 'file': file, 'line': line}


def test_http_query_names_are_preserved_values_are_redacted_and_routes_ignore_query(tmp_path):
    (tmp_path / 'client.ts').write_text('''fetch('/api/articles?author=alice');
fetch('/api/articles?tag=secret-tag');
fetch('/api/articles?favorited=true');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/articles', 'api.py', 1)]})

    assert {call['path'] for call in result['calls']} == {
        '/api/articles?author={value}', '/api/articles?tag={value}', '/api/articles?favorited={value}'
    }
    assert len(result['matches']) == 3
    assert {match['endpoint_path'] for match in result['matches']} == {'/api/articles'}
    assert 'alice' not in str(result) and 'secret-tag' not in str(result)


def test_query_values_are_redacted_when_url_base_is_unresolved():
    from aletheore.http_client_calls import _normalise_url

    result = _normalise_url('{base}/api/articles?token=private-value', inferred=True)

    assert result['path'] == '/api/articles?token={value}'
    assert 'private-value' not in str(result)


def test_literal_and_parameter_routes_are_both_retained_as_ambiguous(tmp_path):
    (tmp_path / 'client.ts').write_text("fetch('/api/articles/feed');\n")
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/articles/:slug', 'api.py', 1),
        ep('GET', '/api/articles/feed', 'api.py', 2),
    ]})

    # Declaration order and framework dispatch decide which route runs, so both stay as ambiguous candidates.
    assert {m['endpoint_path'] for m in result['matches']} == {'/api/articles/feed', '/api/articles/:slug'}
    assert all(m['ambiguous'] for m in result['matches'])


def test_missing_client_symbol_is_recovered_from_unique_call_site(tmp_path):
    from aletheore.http_client_calls import _attach_missing_call_symbols

    (tmp_path / 'client.ts').write_text("function favoriteAction() {\n  fetch('/api/articles/feed');\n}\n")
    call = {'file': 'client.ts', 'line': 2, 'column': 3, 'symbol': None}

    _attach_missing_call_symbols(tmp_path, [call], [tmp_path / 'client.ts'])

    assert call['symbol'] == 'favoriteAction'


def test_multi_repo_scan_matches_frontend_call_to_backend_route(tmp_path):
    from aletheore.http_client_calls import map_http_clients_multi_repo

    backend, frontend = tmp_path / 'backend', tmp_path / 'frontend'
    backend.mkdir()
    frontend.mkdir()
    (backend / 'app.py').write_text('''from fastapi import FastAPI
app = FastAPI()
@app.get('/api/articles/feed')
def article_feed():
    return []
''')
    (frontend / 'client.ts').write_text("export function loadFeed() { return fetch('/api/articles/feed'); }\n")

    result = map_http_clients_multi_repo([backend, frontend])

    assert len(result['matches']) == 1
    assert result['matches'][0]['call_repository'] == 'frontend'
    assert result['matches'][0]['endpoint_repository'] == 'backend'
    assert result['matches'][0]['call_symbol'] == 'loadFeed'
    assert result['local_matches'] == []
    assert len(result['coverage']) == 2


def test_client_calls_in_e2e_test_files_are_marked(tmp_path):
    (tmp_path / 'client.e2e.tsx').write_text("fetch('/api/articles/feed');\n")
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})

    assert len(result['calls']) == 1
    assert result['calls'][0]['is_test'] is True


def test_static_calls_join_by_method_and_route_shape_without_values(tmp_path):
    (tmp_path / 'web.ts').write_text('''function load(id: string) {
  fetch(`/api/users/${id}`);
  fetch('/api/users/42?token=secret-1', {method: 'POST'});
  axios.get('/api/users/42');
  fetch('/api/users/42', {method: selected});
  fetch('https://third.example/api/users/42');
  fetch(`/api/users/user-${id}`);
}
''')
    (tmp_path / 'client.py').write_text('''import requests
def load():
    requests.get('/api/users/42')
    requests.delete('/api/users/42#secret-2')
''')
    (tmp_path / 'client.go').write_text('''package main
func load() {
 http.Get("/api/users/42")
 http.NewRequest("DELETE", "/api/users/42", nil)
}
''')
    routes = {'checked':True, 'endpoints':[ep('GET','/api/users/<int:id>','api.py',10),
              ep('POST','/api/users/{id}','api.py',20), ep('DELETE','/api/users/:id','api.py',30)]}
    result = map_http_clients(tmp_path, routes)
    assert len(result['calls']) == 9
    assert len(result['matches']) == 8
    assert {(x['method'], x['endpoint_path']) for x in result['matches']} == {
        ('GET', '/api/users/<int:id>'), ('POST', '/api/users/{id}'), ('DELETE', '/api/users/:id')}
    assert {x['client'] for x in result['matches']} == {'requests.get','requests.delete','http.Get','http.NewRequest','fetch','axios.get'}
    assert all(not x['ambiguous'] for x in result['matches'])
    assert sum(x['evidence_type'] == 'static-candidate' for x in result['matches']) == 1
    assert next(x for x in result['matches'] if x['evidence_type'] == 'static-candidate')['call_note'] == 'absolute URL origin not verified'
    assert 'secret-1' not in str(result) and 'secret-2' not in str(result)
    assert result['coverage']['excluded_calls'] == {'dynamic or unsupported method':1}


def test_http_client_call_after_two_megabytes_is_scanned(tmp_path):
    (tmp_path / 'client.py').write_text(
        "#" + ("x" * (2 * 1024 * 1024)) + "\nimport requests\nrequests.get('/api/users/42')\n",
        encoding='utf-8',
    )
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 10),
    ]})
    assert any(call['file'] == 'client.py' and call['path'] == '/api/users/42' for call in result['calls'])


def test_partial_interpolation_preserves_fixed_text(tmp_path):
    (tmp_path/'client.js').write_text('fetch(`/files/item-${id}.pdf`); fetch(`/v${version}/users`);')
    routes = {'checked':True, 'endpoints':[ep('GET','/files/item-7.pdf','api.py',1), ep('GET','/files/item-7.png','api.py',2), ep('GET','/v2/users','api.py',3), ep('GET','/other/users','api.py',4)]}
    result = map_http_clients(tmp_path, routes)
    assert {m['endpoint_line'] for m in result['matches']} == {1,3}
    assert all(m['confidence']=='inferred' for m in result['matches'])


def test_ambiguous_matches_and_no_endpoint_scan_are_explicit(tmp_path):
    (tmp_path / 'client.js').write_text('fetch("/users/10");')
    routes = {'checked': True, 'endpoints':[ep('GET','/users/{id}','a.py',1), ep('GET','/users/:name','b.py',2)]}
    result = map_http_clients(tmp_path, routes)
    assert len(result['matches']) == 2 and all(x['ambiguous'] for x in result['matches'])
    result = map_http_clients(tmp_path, {'checked':False,'endpoints':[]})
    assert result['calls'] and not result['matches'] and result['routes_checked'] is False


def test_optional_route_segments_can_be_present_or_omitted(tmp_path):
    (tmp_path/'client.js').write_text('fetch("/users/posts"); fetch("/users/7/posts"); fetch("/tags"); fetch("/tags/no/extra");')
    routes = {'checked': True, 'endpoints': [ep('GET','/users/:id?/posts','a.js',1), ep('GET','/{locale?}/tags','b.cs',2)]}
    result = map_http_clients(tmp_path, routes)
    assert {m['literal_path'] for m in result['matches']} == {'/users/posts','/users/7/posts','/tags'}
    assert len(result['matches']) == 3
    assert all(m['confidence']=='inferred' and 'optional route parameter' in m['call_note'] for m in result['matches'])


def test_middle_wildcard_requires_matching_suffix(tmp_path):
    (tmp_path/'client.js').write_text('fetch("/files/a/b/preview"); fetch("/files/preview"); fetch("/files/a/b/edit");')
    routes = {'checked': True, 'endpoints': [ep('GET','/files/{path:.*}/preview','a.py',1)]}
    result = map_http_clients(tmp_path, routes)
    assert {m['literal_path'] for m in result['matches']} == {'/files/a/b/preview','/files/preview'}
    assert all(m['confidence']=='inferred' for m in result['matches'])


def test_specific_and_parameter_routes_both_match_and_bad_methods_do_not(tmp_path):
    (tmp_path / 'client.js').write_text('fetch("/users/me"); fetch("/users/xyz", {method:"POST"});')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[
        ep('GET','/users/:id','api.js',1), ep('GET','/users/me','api.js',2), ep('GET','/users/{id:int}','api.js',3)]})
    assert {m['endpoint_line'] for m in result['matches']} == {1, 2}
    assert all(m['ambiguous'] for m in result['matches'])


def test_http_matches_flow_through_scan_and_change_impact(tmp_path):
    from aletheore.evidence import scan_repository
    from aletheore.change_impact import change_impact
    (tmp_path / 'api.py').write_text('''from flask import Flask
app = Flask(__name__)
@app.get('/api/users/<int:id>')
def get_user(id):
    return str(id)
''')
    (tmp_path / 'client.js').write_text('''function load(id) { return fetch(`/api/users/${id}`); }''')
    evidence = scan_repository(tmp_path, check_vulnerabilities=False, check_licenses=False,
                               scan_git_history=False, check_static_analysis=False)
    assert len(evidence['repository']['http_clients']['matches']) == 1
    result = change_impact(evidence, tmp_path, targets=['api.py:get_user'])
    assert len(result['http_clients']) == 1
    assert result['http_clients'][0]['call_file'] == 'client.js'
    assert any('static path matches' in note for note in result['limits'])


def test_http_client_query_reports_unmatched_and_unreferenced(tmp_path):
    from aletheore.query import find_http_clients
    (tmp_path/'client.js').write_text('fetch("/users"); fetch("/unknown");')
    routes = {'checked':True,'endpoints':[ep('GET','/users','api.py',1),ep('GET','/health','api.py',2)]}
    evidence = {'repository':{'api_endpoints':routes,'http_clients':map_http_clients(tmp_path,routes)}}
    result = find_http_clients(evidence,None)
    assert [c['path'] for c in result['unmatched_calls']] == ['/unknown']
    assert [e['path'] for e in result['routes_without_candidates']] == ['/health']
    assert len(find_http_clients(evidence,'/users')['matches']) == 1
    assert not find_http_clients(evidence,'/users')['unmatched_calls']
    assert not find_http_clients({'repository':{}},None)['checked']


def test_http_client_query_surfaces_method_and_near_path_hints_as_candidates(tmp_path):
    from aletheore.query import find_http_clients
    (tmp_path/'client.js').write_text('fetch("/users/7", {method: "POST"}); fetch("/user/8");')
    routes = {'checked':True,'endpoints':[
        ep('GET','/users/{id}','api.py',1),
        ep('GET','/users/7','api.py',2),
    ]}
    evidence = {'repository':{'api_endpoints':routes,'http_clients':map_http_clients(tmp_path,routes)}}
    result = find_http_clients(evidence, None)
    assert {(item['kind'], item['call_method'], item['route_method'], item['route_path'])
            for item in result['drift_candidates']} == {
        ('method_mismatch_candidate','POST','GET','/users/7'),
        ('method_mismatch_candidate','POST','GET','/users/{id}'),
        ('near_path_candidate','GET','GET','/users/{id}')}
    assert all(item['confidence'] == 'inferred' for item in result['drift_candidates'])
    scoped = find_http_clients(evidence, '/user/8')
    assert all(item['call_path'] == '/user/8' for item in scoped['drift_candidates'])


def test_overview_surfaces_http_candidate_coverage(tmp_path):
    from aletheore.evidence import scan_repository
    from aletheore.query import find_repo_overview
    (tmp_path/'client.js').write_text('fetch("/missing"); fetch(dynamic);')
    evidence = scan_repository(tmp_path, check_vulnerabilities=False, check_licenses=False, scan_git_history=False, check_static_analysis=False)
    summary = find_repo_overview(evidence)['http_summary']
    assert summary['checked'] and summary['routes_checked']
    assert summary['call_count'] == summary['unmatched_call_count'] == 1
    assert summary['candidate_count'] == 0 and summary['unresolved_call_count'] >= 1


def test_angular_http_client_literal_method(tmp_path):
    (tmp_path / 'client.ts').write_text('class C { load() { return this.http.get("/api/users/1"); } }')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users/{id}','api.py',2)]})
    assert [(x['client'], x['method']) for x in result['matches']] == [('this.http.get','GET')]


def test_catchall_routes_are_explicitly_unverified_candidates(tmp_path):
    (tmp_path / 'client.js').write_text('fetch("/api/missing");')
    result = map_http_clients(tmp_path, {'checked':True, 'endpoints':[ep('ANY','*unmatched_route','routes.rb',7)]})
    assert len(result['matches']) == 1
    link = result['matches'][0]
    assert link['confidence'] == 'inferred' and link['evidence_type'] == 'static-candidate'
    assert 'catch-all' in link['call_note']


def test_websocket_clients_link_only_to_websocket_routes(tmp_path):
    (tmp_path / 'client.ts').write_text('''
      const direct = new WebSocket('wss://private.example/ws/users/4');
      websockets.connect('/ws/users/5');
      fetch('/ws/users/6');
    ''')
    routes = {'checked': True, 'endpoints': [
        {'method': 'WEBSOCKET', 'path': '/ws/users/{id}', 'file': 'server.py', 'line': 3, 'framework': 'starlette'},
        ep('GET', '/ws/users/{id}', 'server.py', 4),
    ]}
    result = map_http_clients(tmp_path, routes)
    assert {(call['method'], call['path']) for call in result['websocket_calls']} == {
        ('WEBSOCKET', '/ws/users/4'), ('WEBSOCKET', '/ws/users/5')}
    assert len(result['websocket_matches']) == 2
    assert all(link['endpoint_method'] == 'WEBSOCKET' for link in result['websocket_matches'])
    assert all(link['confidence'] == 'inferred' and link['evidence_type'] == 'static-candidate'
               for link in result['websocket_matches'])
    assert 'private.example' not in str(result)


def test_fetch_options_allow_unrelated_shorthand_but_not_dynamic_method(tmp_path):
    (tmp_path / 'client.js').write_text('fetch("/upload", {method: "POST", headers}); fetch("/upload", {method});')
    result = map_http_clients(tmp_path, {'checked':True, 'endpoints':[ep('POST','/upload','api.py',1)]})
    assert len(result['matches']) == 1
    assert result['coverage']['excluded_calls']['dynamic or unsupported method'] == 1


def test_static_html_forms_join_without_recording_query_values(tmp_path):
    (tmp_path / 'view.html').write_text('''<form action="/profile?token=secret" method="post"></form>
<form action="/dynamic/{{id}}" method="post"></form>
<form action="https://example.com/profile" method="post"></form>
<form action="/profile" method="post" method="get"></form>''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('POST','/profile','api.js',1)]})
    assert len(result['matches']) == 1
    assert result['matches'][0]['source'] == 'html.parser'
    assert result['matches'][0]['literal_path'] == '/profile?token={value}'
    assert 'secret' not in str(result)


def test_html_form_and_link_templates_match_routes_as_inferred_candidates(tmp_path):
    (tmp_path / 'view.html').write_text('''<form action="/users/{{ user.id }}" method="post"></form>
<a href="/users/<%= user_id %>">User</a>
<form action="/{{ unanchored }}" method="post"></form>''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('POST', '/users/{id}', 'api.py', 1),
        ep('GET', '/users/{id}', 'api.py', 2),
    ]})

    assert len(result['matches']) == 2
    assert all(match['confidence'] == 'inferred' for match in result['matches'])
    assert len(result['coverage']['unresolved_calls']) == 1
    assert result['coverage']['unresolved_calls'][0]['reason'] == 'dynamic or unsupported URL'




def test_rtk_query_and_axios_object_are_collected_by_default(tmp_path):
    (tmp_path / 'client.ts').write_text('''const api = createApi({
 baseQuery: fetchBaseQuery({baseUrl: '/api'}),
 endpoints: builder => ({
  getUser: builder.query({query: (id) => `users/${id}`} ),
  saveUser: builder.mutation({query: () => ({url: 'users', method: 'POST'})})
 })
});
axios({ url: '/api/users', method: 'post' });
''')
    routes = {'checked': True, 'endpoints':[ep('GET','/api/users/{id}','api.py',1), ep('POST','/api/users','api.py',2)]}
    result = map_http_clients(tmp_path, routes)
    assert {(m['client'], m['method'], m['endpoint_line']) for m in result['matches']} == {
        ('builder.query','GET',1), ('builder.mutation','POST',2), ('axios','POST',2)}
    assert all(m['confidence'] == 'matched' for m in result['matches'])


def test_rtk_unknown_base_is_inferred_and_queries_are_not_stored(tmp_path):
    (tmp_path / 'client.ts').write_text("const api = builder.query({ query: () => '/users?token=secret' });")
    result = map_http_clients(tmp_path, {'checked':True, 'endpoints':[ep('GET','/users','api.py',1)]})
    assert result['matches'][0]['confidence'] == 'inferred'
    assert result['calls'][0]['note'] == 'request base URL is not statically resolved'
    assert 'secret' not in str(result)


def test_angular_field_prefix_and_absolute_urls_are_inferred_candidates(tmp_path):
    (tmp_path / 'client.ts').write_text('''class Client {
 private hostServer = environment.hostServer;
 private readonly host = this.hostServer + '/api/users';
 load(id: string) { return this.http.get(`${this.host}/${id}`); }
 absolute() { return fetch('https://example.org/api/users/2?token=secret'); }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints':[ep('GET','/api/users/{id}','api.py',1)]})
    assert len(result['matches']) == 1
    assert result['matches'][0]['literal_path'] == '/api/users/2?token={value}'
    assert result['matches'][0]['confidence'] == 'inferred'
    assert any(item['file'] == 'client.ts' and item['line'] == 4
               and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])
    assert 'example.org' not in str(result) and 'secret' not in str(result)


def test_dotnet_httpclient_json_extension_methods_match_routes(tmp_path):
    (tmp_path / 'Client.cs').write_text('''using System.Net.Http;
using System.Net.Http.Json;
class Client {
  private HttpClient client;
  async Task Load(User user) {
    await client.GetFromJsonAsync<User>("/api/users/31");
    client.GetFromJsonAsAsyncEnumerable<User>("/api/users/32");
    await client.PostAsJsonAsync("/api/users", user);
    await client.PutAsJsonAsync("/api/users/31", user);
    await client.DeleteFromJsonAsync("/api/users/31");
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
        ep('PUT', '/api/users/{id}', 'api.py', 3), ep('DELETE', '/api/users/{id}', 'api.py', 4),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/31'), ('GET', '/api/users/32'), ('POST', '/api/users'),
        ('PUT', '/api/users/31'), ('DELETE', '/api/users/31')}
    assert len(result['matches']) == 5


def test_csharp_imported_httpclient_wrapper_resolves_static_and_dynamic_urls(tmp_path):
    (tmp_path / 'Api.cs').write_text('''using System.Net.Http;
namespace Api;
public static class Client {
  public static Task<HttpResponseMessage> GetPath(HttpClient client, string path) {
    return client.GetAsync(path);
  }
}
''')
    (tmp_path / 'App.cs').write_text('''using System.Net.Http;
using static Api.Client;
class App {
  async Task Load(HttpClient client, string path) {
    await GetPath(client, "/api/users/41");
    await GetPath(client, path);
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['file']) for call in result['calls']] == [
        ('GET', '/api/users/41', 'App.cs')]
    assert len(result['matches']) == 1
    assert any(item['file'] == 'App.cs' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_cpp_included_httplib_wrapper_resolves_callsite_url(tmp_path):
    (tmp_path / 'api.hpp').write_text('''#include <httplib.h>
#include <string>
namespace api {
inline auto get(httplib::Client& client, const std::string& path) {
    return client.Get(path);
}
}
''')
    (tmp_path / 'client.cpp').write_text('''#include "api.hpp"
#include <httplib.h>
void load(httplib::Client& client) { api::get(client, "/api/users/51"); }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['file']) for call in result['calls']] == [
        ('GET', '/api/users/51', 'client.cpp')]
    assert len(result['matches']) == 1


def test_c_included_libcurl_wrapper_resolves_callsite_url(tmp_path):
    (tmp_path / 'api.h').write_text('''#include <curl/curl.h>
static inline void fetch_user(CURL *client, const char *path) {
    curl_easy_setopt(client, CURLOPT_URL, path);
    curl_easy_setopt(client, CURLOPT_HTTPGET, 1L);
}
''')
    (tmp_path / 'client.c').write_text('''#include "api.h"
void load(CURL *client, const char *path) {
    fetch_user(client, "/api/users/52");
    fetch_user(client, path);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['file']) for call in result['calls']] == [
        ('GET', '/api/users/52', 'client.c')]
    assert len(result['matches']) == 1
    assert any(item['file'] == 'client.c' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_axios_object_and_rtk_absolute_origins_are_inferred(tmp_path):
    (tmp_path / 'client.ts').write_text('''axios({url: '//service.example/api/users', method: 'GET'});
const api = createApi({baseQuery: fetchBaseQuery({baseUrl: 'https://service.example/api'}),
 endpoints: b => ({users: builder.query({query: () => 'users'})})});''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert len(result['matches']) == 2
    assert all(x['confidence'] == 'inferred' and x['call_note'] == 'absolute URL origin not verified' for x in result['matches'])
    assert 'service.example' not in str(result)


def test_any_all_and_implicit_head_methods_are_distinguished(tmp_path):
    (tmp_path / 'client.js').write_text('fetch("/a", {method:"HEAD"}); fetch("/b", {method:"POST"});')
    result = map_http_clients(tmp_path, {'checked':True, 'endpoints':[ep('GET','/a','server.py',1), ep('ALL','/b','server.py',2)]})
    matches = {x['method']: x for x in result['matches']}
    assert matches['HEAD']['confidence'] == 'inferred'
    assert 'HEAD may be served' in matches['HEAD']['call_note']
    assert matches['POST']['endpoint_method'] == 'ALL'


def test_imported_axios_instances_and_angular_injected_clients(tmp_path):
    (tmp_path / 'client.ts').write_text('''import ax from 'axios';
import { HttpClient } from '@angular/common/http';
const api = ax.create({baseURL: '/api'});
api.get('/users');
class Service { constructor(private client: HttpClient) {} load() { return this.client.get('/api/users'); } }
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert {(m['client'],m['literal_path']) for m in result['matches']} == {('api.get','/api/users'), ('this.client.get','/api/users')}


def test_axios_dynamic_base_and_spread_are_not_claimed_as_exact(tmp_path):
    (tmp_path / 'client.ts').write_text('''import axios from 'axios';
const api = axios.create({baseURL: '/api', ...config});
api.get('/users');''')
    result = map_http_clients(tmp_path, {'checked':True, 'endpoints':[ep('GET','/users','api.py',1)]})
    assert len(result['matches']) == 1 and result['matches'][0]['confidence'] == 'inferred'
    assert result['matches'][0]['call_note'] == 'HTTP client base URL not statically resolved'


def test_httpx_and_generic_requests_methods_and_unresolved_evidence(tmp_path):
    (tmp_path / 'client.py').write_text('''import httpx, requests
def load(url):
 httpx.get('/users')
 requests.request('POST', '/users')
 httpx.get(url)
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users','api.py',1), ep('POST','/users','api.py',2)]})
    assert {(m['client'],m['method']) for m in result['matches']} == {('httpx.get','GET'),('requests.request','POST')}
    assert result['coverage']['unresolved_calls'] == [{'file':'client.py','line':5,'column':2,'symbol':'load','reason':'dynamic or unsupported URL','method':'GET','client':'httpx.get'}]


def test_go_constants_and_typed_http_clients_are_candidates(tmp_path):
    (tmp_path / 'client.go').write_text('''package main
const base = "https://service.example"
const endpoint = "/api/users"
func run() {
  http.Get(base + endpoint)
  c := &http.Client{}
  c.Get("https://service.example/api/users")
}
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert len(result['matches']) == 2
    assert all(x['confidence'] == 'inferred' for x in result['matches'])
    assert 'service.example' not in str(result)


def test_go_aliased_package_typed_parameter_and_method_constants(tmp_path):
    (tmp_path/'client.go').write_text('''package sample
import h "net/http"
const method = "DELETE"
func run(client *h.Client, dynamic string) {
 h.NewRequestWithContext(ctx, h.MethodPost, "/users", nil)
 h.NewRequest(method, "/users", nil)
 h.NewRequest("", "/users", nil)
 client.Get("/users")
 h.NewRequest(dynamic, "/users", nil)
}
''')
    endpoints = [ep(verb, '/users', 'api.py', i) for i, verb in enumerate(('GET', 'POST', 'DELETE'), 1)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    assert [m['method'] for m in result['matches']].count('GET') == 2
    assert {m['method'] for m in result['matches']} == {'GET', 'POST', 'DELETE'}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert any(x['reason'] == 'dynamic or unsupported method' for x in result['coverage']['unresolved_calls'])


def test_component_scripts_and_python_session_clients_are_included(tmp_path):
    (tmp_path / 'widget.vue').write_text('''<template><div>hi</div></template>
<script setup lang="ts">
const api = axios.create({baseURL: '/api'});
api.get('/users');
</script>
''')
    (tmp_path / 'client.py').write_text('''import httpx
client = httpx.Client()
client.get('/api/users')
''')
    result = map_http_clients(tmp_path, {'checked':True, 'endpoints':[ep('GET','/api/users','api.py',1)]})
    byfile = {m['call_file']:m for m in result['matches']}
    assert set(byfile) == {'widget.vue','client.py'}
    assert byfile['widget.vue']['call_line'] == 4 and byfile['widget.vue']['confidence'] == 'inferred'
    assert byfile['client.py']['confidence'] == 'inferred'


def test_deep_string_composition_does_not_crash_scanning(tmp_path):
    (tmp_path / 'client.ts').write_text('fetch(' + '+'.join(["'/a'"] * 200) + ');')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[]})
    assert result['checked'] and result['coverage']['unresolved_calls']


def test_ruby_rust_php_and_csharp_http_clients(tmp_path):
    samples = {
        'client.rb': 'def run; Net::HTTP.get(URI("https://x.example/api/users")); end',
        'client.rs': 'fn run() { let r = reqwest::get("https://x.example/api/users").await; }',
        'client.php': '<?php function run(){ Http::get("https://x.example/api/users"); }',
        'client.cs': 'class A { HttpClient client; void run(){ client.GetAsync("/api/users"); }}',
    }
    for file, content in samples.items():
        (tmp_path/file).write_text(content)
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert {m['call_file'] for m in result['matches']} == set(samples)
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert 'x.example' not in str(result)


def test_java_kotlin_swift_and_c_client_evidence(tmp_path):
    samples = {
      'client.java': 'class A { void run(){ HttpRequest.newBuilder(URI.create("https://x.example/api/users")).GET().build(); }}',
      'client.kt': 'import io.ktor.client.*\nfun run(){ client.get("https://x.example/api/users") }',
      'client.swift': 'func run() { URLSession.shared.data(from: URL(string: "https://x.example/api/users")!) }',
      'client.c': 'void run(){ curl_easy_setopt(curl, CURLOPT_URL, "https://x.example/api/users"); }',
    }
    for name, content in samples.items():
        (tmp_path/name).write_text(content)
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert {x['call_file'] for x in result['matches']} == {'client.java','client.kt','client.swift'}
    assert any(x['file']=='client.c' and x['reason']=='HTTP method configured separately' for x in result['coverage']['unresolved_calls'])
    assert 'x.example' not in str(result)


def test_java_jaxrs_client_target_requests_and_dynamic_paths(tmp_path):
    (tmp_path/'Client.java').write_text('''import jakarta.ws.rs.client.Client;
import jakarta.ws.rs.client.Entity;
class Api {
  void load(Client client, String runtimePath) {
    client.target("/api/users/12").request().get();
    client.target("/api/users").request().post(Entity.json("{}"));
    client.target(runtimePath).request().get();
    unrelated.target("/api/users/13").request().get();
  }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.java', 1), ep('POST', '/api/users', 'api.java', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/12'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 2
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])


def test_java_apache_uribuilder_paths_resolve_in_http_request_constructors(tmp_path):
    (tmp_path/'Client.java').write_text('''import org.apache.http.client.methods.HttpGet;
import org.apache.http.impl.client.CloseableHttpClient;
import org.apache.http.client.utils.URIBuilder;
class Api {
  CloseableHttpClient client;
  void load(String dynamicPath) throws Exception {
    client.execute(new HttpGet(new URIBuilder("https://private.example/v1")
      .setPath("/api/users/14").build()));
    client.execute(new HttpGet(new URIBuilder().setPathSegments("api", "users", "15").build()));
    client.execute(new HttpGet(new URIBuilder().setPath(dynamicPath).build()));
  }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.java', 1),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/14'), ('GET', '/api/users/15'),
    }
    assert len(result['matches']) == 2
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)


def test_kotlin_generic_and_configured_request_calls(tmp_path):
    (tmp_path/'client.kt').write_text('''import io.ktor.client.*
fun run() {
 client.get<User>("/users/$id")
 client.get("/users/${user.id}")
 client.request(urlString="/users") { method = HttpMethod.Post }
 client.request("/users") { method = unknown }
}''')
    routes = {'checked':True,'endpoints':[ep('GET','/users/{id}','api.py',1),ep('POST','/users','api.py',2)]}
    result = map_http_clients(tmp_path,routes)
    assert [m['method'] for m in result['matches']] == ['GET','GET','POST']
    assert all(m['confidence']=='inferred' for m in result['matches'])
    assert any(u['reason']=='dynamic or unsupported method' for u in result['coverage']['unresolved_calls'])


def test_kotlin_retrofit_interface_annotations_match_and_keep_dynamic_urls_unresolved(tmp_path):
    (tmp_path/'Api.kt').write_text('''import retrofit2.http.GET as Fetch
import retrofit2.http.HTTP
import retrofit2.http.Url
interface Api {
  @Fetch("api/users/{id}") suspend fun user(id: String): User
  @HTTP(method = "POST", path = "api/users") suspend fun create(): User
  @Fetch suspend fun dynamic(@Url url: String): User
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.kt', 1), ep('POST', '/api/users', 'api.kt', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/{param}'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 2
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])


def test_csharp_send_request_objects(tmp_path):
    (tmp_path/'client.cs').write_text('''class A { HttpClient client;
 void Run() {
 client.SendAsync(new HttpRequestMessage(HttpMethod.Post, "/users"));
 var request = new HttpRequestMessage(HttpMethod.Delete, "/users");
 client.SendAsync(request);
 request.Method = HttpMethod.Get;
 client.SendAsync(request);
 client.SendAsync(new HttpRequestMessage(dynamicMethod, "/users"));
 }}''')
    routes = {'checked':True,'endpoints':[ep('POST','/users','api.py',1),ep('DELETE','/users','api.py',2),ep('GET','/users','api.py',3)]}
    result = map_http_clients(tmp_path,routes)
    assert [m['method'] for m in result['matches']] == ['POST','DELETE']
    assert all(m['confidence']=='inferred' for m in result['matches'])
    assert {u['reason'] for u in result['coverage']['unresolved_calls']} == {'dynamic or unsupported method','dynamic or unsupported request object'}


def test_csharp_httpwebrequest_static_method_and_single_sink(tmp_path):
    (tmp_path/'client.cs').write_text('''using System.Net;
class Client {
  void Load() {
    HttpWebRequest request = (HttpWebRequest)WebRequest.Create("https://private.example/api/users/28");
    request.Method = "POST";
    request.GetRequestStream();
    request.GetResponse();
  }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('POST', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('POST', '/api/users/28')]
    assert len(result['matches']) == 1
    assert 'private.example' not in str(result)


def test_csharp_httpwebrequest_keeps_dynamic_values_unresolved(tmp_path):
    (tmp_path/'client.cs').write_text('''using System.Net;
class Client {
  void Load(string address, string method) {
    HttpWebRequest dynamicUrl = (HttpWebRequest)WebRequest.Create(address);
    dynamicUrl.GetResponse();
    HttpWebRequest dynamicMethod = (HttpWebRequest)WebRequest.Create("/users");
    dynamicMethod.Method = method;
    dynamicMethod.GetResponse();
  }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users', 'api.py', 1)]})
    assert not result['calls']
    assert {item['reason'] for item in result['coverage']['unresolved_calls']} == {
        'dynamic or unsupported URL', 'dynamic or unsupported method',
    }


def test_csharp_uribuilder_initializer_and_path_assignment_resolve_request_urls(tmp_path):
    (tmp_path/'client.cs').write_text('''using System.Net;
class Client {
  HttpClient client;
  void Load(string runtimeBase, string runtimePath) {
    client.GetAsync(new UriBuilder("https://private.example/v1") { Path = "/api/users/41" }.Uri);
    var builder = new UriBuilder("https://private.example/v1");
    builder.Path = "/api/users/42";
    client.GetAsync(builder.Uri);
    var runtimeBuilder = new UriBuilder(runtimeBase);
    runtimeBuilder.Path = runtimePath;
    client.GetAsync(runtimeBuilder.Uri);
    HttpWebRequest request = (HttpWebRequest)WebRequest.Create(builder.Uri);
    request.GetResponse();
  }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/41'), ('GET', '/api/users/42'), ('GET', '/api/users/42'),
    }
    assert len(result['matches']) == 3
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)


def test_csharp_uribuilder_initializer_with_dynamic_path_stays_unresolved(tmp_path):
    (tmp_path / 'client.cs').write_text('''using System.Net;
class Client {
  HttpClient client;
  void Load(string runtimePath) {
    client.GetAsync(new UriBuilder("https://example.com") { Path = runtimePath }.Uri);
  }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/', 'api.py', 1)]})
    assert result['calls'] == []
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])


def test_csharp_restsharp_execute_request_matches_literal_route(tmp_path):
    (tmp_path / 'Client.cs').write_text('''using RestSharp;
class Client {
  async Task Load() {
    var client = new RestClient("https://private.example");
    var request = new RestRequest("/api/users/7", Method.Get);
    await client.ExecuteAsync(request);
    await client.ExecuteAsync(new RestRequest("/api/users", Method.Post));
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})

    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 2
    assert 'private.example' not in str(result)


def test_ruby_request_objects_sessions_and_interpolation(tmp_path):
    (tmp_path/'client.rb').write_text('''Net::HTTP.post(URI("https://example.com/users"), body)
Net::HTTP::Delete.new("/users/7")
RestClient::Request.execute(method: :put, url: "/users/7")
Net::HTTP.start("example.com") {|http| http.get("/users/#{id}") }
Net::HTTP.get("example.com", "/users/7")
''')
    routes = {'checked':True,'endpoints':[ep('POST','/users','api.py',1),ep('DELETE','/users/{id}','api.py',2),ep('PUT','/users/{id}','api.py',3),ep('GET','/users/{id}','api.py',4)]}
    result = map_http_clients(tmp_path,routes)
    assert [m['method'] for m in result['matches']] == ['POST','DELETE','PUT','GET','GET']
    assert all(m['confidence']=='inferred' for m in result['matches'])
    assert 'example.com' not in str(result)


def test_java_declarative_clients_are_not_server_routes(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'Feign.java').write_text('@FeignClient(name="users", path="/api") interface Client { @GetMapping("/users/{id}") User getUser(String id); }')
    (tmp_path/'Retrofit.java').write_text('import retrofit2.http.*; interface Api { @POST("users") Call<User> create(); }')
    (tmp_path/'Exchange.java').write_text('@HttpExchange("/api") interface Api { @DeleteExchange("/users/{id}") void remove(); }')
    endpoints = map_api_endpoints(tmp_path)
    assert not any(e['file']=='Feign.java' for e in endpoints['endpoints'])
    routes = {'checked':True,'endpoints':[ep('GET','/api/users/{id}','api.py',1),ep('POST','/users','api.py',2),ep('DELETE','/api/users/{id}','api.py',3)]}
    result = map_http_clients(tmp_path,routes)
    assert {(m['call_file'],m['method']) for m in result['matches']} == {('Feign.java','GET'),('Retrofit.java','POST'),('Exchange.java','DELETE')}
    assert all(m['confidence']=='inferred' and 'declarative client interface' in m['call_note'] for m in result['matches'])


def test_java_microprofile_rest_client_interfaces_match_jaxrs_paths(tmp_path):
    (tmp_path/'Client.java').write_text('''import jakarta.ws.rs.DELETE;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.POST;
import jakarta.ws.rs.Path;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;

@Path("/api/v2")
@RegisterRestClient(configKey = "users")
interface UsersClient {
    @GET @Path("/users/{id}") User getUser(String id);
    @POST @Path("/users") User createUser(User user);
    @DELETE @Path("/users/{id}") void deleteUser(String id);
}
''')
    routes = {'checked':True,'endpoints':[
        ep('GET','/api/v2/users/{id}','api.py',1),
        ep('POST','/api/v2/users','api.py',2),
        ep('DELETE','/api/v2/users/{id}','api.py',3),
    ]}
    result = map_http_clients(tmp_path, routes)
    assert {(m['method'],m['endpoint_path']) for m in result['matches']} == {
        ('GET','/api/v2/users/{id}'), ('POST','/api/v2/users'), ('DELETE','/api/v2/users/{id}')}
    assert all('declarative client interface' in m['call_note'] for m in result['matches'])
    assert 'configKey' not in str(result)


def test_java_feign_resolves_checked_in_property_placeholders_and_defaults(tmp_path):
    (tmp_path/'Client.java').write_text('''import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;
@FeignClient(name="users", url="${users.base-url:https://private.example/v1}", path="/api")
interface UsersClient { @GetMapping("/users") Object get(); }
''')
    (tmp_path/'application.properties').write_text('users.base-url=https://private.example/v2')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/v2/api/users','api.py',1)]})
    assert [(call['method'],call['path']) for call in result['calls']] == [('GET','/v2/api/users')]
    assert len(result['matches']) == 1
    assert 'private.example' not in str(result)


def test_java_feign_conflicting_property_placeholder_stays_unresolved(tmp_path):
    (tmp_path/'Client.java').write_text('''import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;
@FeignClient(name="users", url="${users.base-url}", path="/api")
interface UsersClient { @GetMapping("/users") Object get(); }
''')
    (tmp_path/'one.properties').write_text('users.base-url=https://one.example/v1')
    (tmp_path/'two.properties').write_text('users.base-url=https://two.example/v2')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'one.example' not in str(result) and 'two.example' not in str(result)


def test_java_micronaut_declarative_clients_resolve_client_prefix_and_verbs(tmp_path):
    (tmp_path/'Client.java').write_text('''import io.micronaut.http.annotation.Delete;
import io.micronaut.http.annotation.Get;
import io.micronaut.http.annotation.Post;
import io.micronaut.http.client.annotation.Client;

@Client("/api")
interface UsersClient {
    @Get("/users/{id}") Object get(String id);
    @Post("/users") Object create();
    @Delete("/users/{id}") void delete(String id);
}
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[
        ep('GET','/api/users/{id}','api.py',1), ep('POST','/api/users','api.py',2),
        ep('DELETE','/api/users/{id}','api.py',3),
    ]})
    assert {(call['method'],call['path']) for call in result['calls']} == {
        ('GET','/api/users/{param}'), ('POST','/api/users'), ('DELETE','/api/users/{param}')}
    assert {(match['method'],match['endpoint_path']) for match in result['matches']} == {
        ('GET','/api/users/{id}'), ('POST','/api/users'), ('DELETE','/api/users/{id}')}
    assert all(match['confidence'] == 'inferred' for match in result['matches'])


def test_java_micronaut_service_id_resolves_checked_in_properties(tmp_path):
    (tmp_path/'Client.java').write_text('''import io.micronaut.http.annotation.Get;
import io.micronaut.http.client.annotation.Client;
@Client(id="users") interface UsersClient { @Get("/users") Object get(); }
''')
    (tmp_path/'application.properties').write_text('micronaut.http.services.users.url=https://private.example/v2')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/v2/users','api.py',1)]})
    assert [(call['method'],call['path']) for call in result['calls']] == [('GET','/v2/users')]
    assert len(result['matches']) == 1
    assert 'private.example' not in str(result)


def test_java_micronaut_service_yaml_urls_with_same_path_are_safe_candidates(tmp_path):
    (tmp_path/'Client.java').write_text('''import io.micronaut.http.annotation.Get;
import io.micronaut.http.client.annotation.Client;
@Client("users") interface UsersClient { @Get("/users") Object get(); }
''')
    (tmp_path/'application.yml').write_text('''micronaut:
  http:
    services:
      users:
        urls:
          - https://one.private.example/v2
          - https://two.private.example/v2
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/v2/users','api.py',1)]})
    assert [(call['method'],call['path']) for call in result['calls']] == [('GET','/v2/users')]
    assert len(result['matches']) == 1
    assert 'private.example' not in str(result)


def test_java_micronaut_multiple_service_paths_remain_unresolved(tmp_path):
    (tmp_path/'Client.java').write_text('''import io.micronaut.http.annotation.Get;
import io.micronaut.http.client.annotation.Client;
@Client("users") interface UsersClient { @Get("/users") Object get(); }
''')
    (tmp_path/'application.properties').write_text('''micronaut.http.services.users.urls[0]=https://one.example/v1
micronaut.http.services.users.urls[1]=https://two.example/v2
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/v1/users','api.py',1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'one.example' not in str(result) and 'two.example' not in str(result)


def test_java_micronaut_absolute_client_base_discards_origin(tmp_path):
    (tmp_path/'Client.java').write_text('''import io.micronaut.http.annotation.Get;
import io.micronaut.http.client.annotation.Client;
@Client("https://private.example/v1") interface UsersClient { @Get("/users") Object get(); }
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/v1/users','api.py',1)]})
    assert [(call['method'],call['path']) for call in result['calls']] == [('GET','/v1/users')]
    assert 'private.example' not in str(result)


def test_java_microprofile_configured_uri_prefixes_interface_and_method_paths(tmp_path):
    (tmp_path/'Client.java').write_text('''import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;
@Path("/api") @RegisterRestClient(configKey="users")
interface UsersClient { @GET @Path("/users/{id}") Object get(String id); }
''')
    (tmp_path/'application.properties').write_text('''users/mp-rest/url=https://private.example/v1
users/mp-rest/uri=https://private.example/v2
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/v2/api/users/{id}','api.py',1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET','/v2/api/users/{param}')]
    assert len(result['matches']) == 1
    assert 'private.example' not in str(result)


def test_java_microprofile_default_config_key_resolves_packaged_interface(tmp_path):
    (tmp_path/'Client.java').write_text('''package com.example;
import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;
@Path("/api") @RegisterRestClient
interface UsersClient { @GET @Path("/users") Object get(); }
''')
    (tmp_path/'application.properties').write_text('com.example.UsersClient/mp-rest/url=https://private.example/service')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/service/api/users','api.py',1)]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET','/service/api/users')]
    assert len(result['matches']) == 1
    assert 'private.example' not in str(result)


def test_java_microprofile_conflicting_checked_in_bases_remain_unresolved(tmp_path):
    (tmp_path/'Client.java').write_text('''import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;
@Path("/api") @RegisterRestClient(configKey="users")
interface UsersClient { @GET @Path("/users") Object get(); }
''')
    (tmp_path/'one.properties').write_text('users/mp-rest/uri=https://one.example/v1')
    (tmp_path/'two.properties').write_text('users/mp-rest/uri=https://two.example/v2')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']
    assert 'one.example' not in str(result) and 'two.example' not in str(result)


def test_java_microprofile_dynamic_path_is_reported_unresolved(tmp_path):
    (tmp_path/'Client.java').write_text('''import jakarta.ws.rs.GET;
import jakarta.ws.rs.Path;
import org.eclipse.microprofile.rest.client.inject.RegisterRestClient;
@RegisterRestClient interface Client { @GET @Path(PATH) Object get(); }
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users','api.py',1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']


def test_java_declarative_client_retains_all_literal_paths_and_methods(tmp_path):
    (tmp_path/'Client.java').write_text('''@FeignClient(name="users", url="https://private.example/v1", path="/api")
@RequestMapping({"/a", "/b"}) interface Client {
 @RequestMapping(path={"/users", "/members"}, method={RequestMethod.GET, RequestMethod.POST}) User request();
}''')
    expected = {(method, f'/v1/api/{prefix}/{path}') for method in ('GET','POST') for prefix in ('a','b') for path in ('users','members')}
    routes = {'checked':True,'endpoints':[ep(method,path,'api.py',i) for i,(method,path) in enumerate(sorted(expected),1)]}
    result = map_http_clients(tmp_path,routes)
    assert {(m['method'],m['literal_path']) for m in result['matches']} == expected
    assert len(result['matches']) == len(expected)
    assert 'private.example' not in str(result)


def test_typed_java_and_rust_client_methods(tmp_path):
    (tmp_path/'client.java').write_text('''class A {
      RestTemplate client;
      void run(RestTemplate other, HttpMethod dynamic) {
        this.client.getForObject("/users", User.class);
        other.exchange("/users", HttpMethod.POST, entity, User.class);
        other.exchange("/users", dynamic, entity, User.class);
        unrelated.getForObject("/users", User.class);
      }
    }''')
    (tmp_path/'client.rs').write_text('''fn run() {
      let client = reqwest::Client::new();
      client.post("/users").send();
      reqwest::Client::new().delete("/users").send();
      unrelated.get("/users");
    }''')
    endpoints = [ep(verb, '/users', 'api.py', i) for i, verb in enumerate(('GET', 'POST', 'DELETE'), 1)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    assert {(m['call_file'], m['method']) for m in result['matches']} == {
        ('client.java', 'GET'), ('client.java', 'POST'), ('client.rs', 'POST'), ('client.rs', 'DELETE')}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert any(x['file'] == 'client.java' and x['reason'] == 'dynamic or unsupported method' for x in result['coverage']['unresolved_calls'])
    assert all('unrelated' not in c['client'] for c in result['calls'])


def test_rust_imported_clients_and_request_method(tmp_path):
    (tmp_path/'client.rs').write_text('''use reqwest::{Client as HttpClient, Method};
async fn run(injected: &HttpClient, dynamic: Method) {
    let client = HttpClient::new();
    client.request(Method::POST, "/users").send().await;
    injected.get("/users").send().await;
    reqwest::blocking::Client::new().delete("/users").send();
    client.request(dynamic, "/users");
    unrelated.get("/users");
}''')
    endpoints = [ep(verb, '/users', 'api.py', i) for i, verb in enumerate(('GET', 'POST', 'DELETE'), 1)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    assert {m['method'] for m in result['matches']} == {'GET', 'POST', 'DELETE'}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert any(x['reason'] == 'dynamic or unsupported method' for x in result['coverage']['unresolved_calls'])
    assert all('unrelated' not in c['client'] for c in result['calls'])


def test_rust_hyper_clients_and_request_builders_resolve_static_calls(tmp_path):
    (tmp_path/'client.rs').write_text('''use hyper::{Client as HyperClient, Request, Body, Method};
async fn run(client: &HyperClient, dynamic: &str) {
    client.get("/api/users/31").await;
    let local = HyperClient::new();
    local.get("/api/users/32").await;
    let request = Request::builder().method(Method::POST).uri("/api/users").body(Body::empty()).unwrap();
    client.request(request).await;
    let dynamic_request = Request::builder().uri(dynamic).body(Body::empty()).unwrap();
    client.request(dynamic_request).await;
    unrelated.get("/api/users/33").await;
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.rs', 1), ep('POST', '/api/users', 'api.rs', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/31'), ('GET', '/api/users/32'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 3
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])


def test_curl_handle_options_join_only_with_explicit_unambiguous_method(tmp_path):
    (tmp_path/'client.c').write_text('''void run(CURL *a, CURL *b, CURL *c) {
      curl_easy_setopt(a, CURLOPT_URL, "https://secret.example/api/users");
      curl_easy_setopt(a, CURLOPT_CUSTOMREQUEST, "DELETE");
      curl_easy_setopt(b, CURLOPT_POST, 1L);
      curl_easy_setopt(b, CURLOPT_URL, "/api/users");
      curl_easy_setopt(c, CURLOPT_URL, "/api/users");
      curl_easy_setopt(c, CURLOPT_HTTPGET, 1L);
      curl_easy_setopt(c, CURLOPT_POST, 1L);
    }
    void other(CURL *a) { curl_easy_setopt(a, CURLOPT_URL, "/api/users"); }
''')
    (tmp_path/'client.cpp').write_text('void run(CURL *client) { curl_easy_setopt(client, CURLOPT_URL, "/api/users"); curl_easy_setopt(client, CURLOPT_HTTPGET, 1L); }')
    endpoints = [ep(verb, '/api/users', 'api.py', i) for i, verb in enumerate(('GET', 'POST', 'DELETE'), 1)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    assert {(m['call_file'], m['method']) for m in result['matches']} == {('client.c', 'POST'), ('client.c', 'DELETE'), ('client.cpp', 'GET')}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert len([u for u in result['coverage']['unresolved_calls'] if u['reason'] == 'HTTP method configured separately']) == 2
    assert 'secret.example' not in str(result)


def test_php_guzzle_instance_and_injected_client_calls(tmp_path):
    (tmp_path/'client.php').write_text(r'''<?php
use GuzzleHttp\Client as Transport;
function run(Transport $injected, $method) {
  $client = new Transport();
  $client->get("https://private.example/api/users");
  $injected->request("POST", "/api/users");
  $client->request($method, "/api/users");
  $unrelated->get("/api/users");
}
''')
    endpoints = [ep(verb, '/api/users', 'api.py', i) for i, verb in enumerate(('GET', 'POST'), 1)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    assert {m['method'] for m in result['matches']} == {'GET', 'POST'}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert any(x['reason'] == 'dynamic or unsupported method' for x in result['coverage']['unresolved_calls'])
    assert all('unrelated' not in c['client'] for c in result['calls'])
    assert 'private.example' not in str(result)


def test_laravel_http_facade_resolves_import_alias_and_base_url(tmp_path):
    (tmp_path/'client.php').write_text(r'''<?php
use Illuminate\Support\Facades\Http as Api;
function load() {
  Api::baseUrl('https://private.example/v2')->withToken('not-retained')->get('/users/7');
  Api::baseUrl(runtimeBase)->post('/users');
  Unrelated::baseUrl('/ignored')->get('/users');
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/v2/users/{id}', 'api.php', 1), ep('POST', '/users', 'api.php', 2),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/v2/users/7')]
    assert len(result['matches']) == 1
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)
    assert 'not-retained' not in str(result)


def test_java_chained_clients_and_dynamic_method(tmp_path):
    (tmp_path/'client.java').write_text('''class A {
 WebClient api;
 void run(WebClient injected, RestClient other, HttpMethod dynamic) {
   api.get().uri("https://private.example/api/users").retrieve();
   injected.method(HttpMethod.POST).uri("/api/users").retrieve();
   other.delete().uri("/api/users").retrieve();
   injected.method(dynamic).uri("/api/users");
   unrelated.get().uri("/api/users");
 }
}''')
    endpoints = [ep(verb, '/api/users', 'api.py', i) for i, verb in enumerate(('GET', 'POST', 'DELETE'), 1)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    assert {m['method'] for m in result['matches']} == {'GET', 'POST', 'DELETE'}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert any(x['reason'] == 'dynamic or unsupported method' for x in result['coverage']['unresolved_calls'])
    assert all('unrelated' not in c['client'] for c in result['calls'])
    assert 'private.example' not in str(result)


def test_swift_urlrequest_method_and_unresolved_conflicts(tmp_path):
    (tmp_path/'client.swift').write_text('''func run() {
 var request = URLRequest(url: URL(string: "https://private.example/api/users")!)
 request.httpMethod = "POST"
 URLSession.shared.data(for: request)
 var other = URLRequest(url: URL(string: "/api/users")!)
 URLSession.shared.dataTask(with: other)
 var dynamic = URLRequest(url: URL(string: "/api/users")!)
 dynamic.httpMethod = someMethod
 URLSession.shared.data(for: dynamic)
}''')
    endpoints = [ep(verb, '/api/users', 'api.py', i) for i, verb in enumerate(('GET', 'POST'), 1)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    assert {m['method'] for m in result['matches']} == {'GET', 'POST'}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert any(x['reason'] == 'dynamic or unsupported method' for x in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)


def test_swift_urlcomponents_static_path_resolves_urlsession_request(tmp_path):
    (tmp_path/'client.swift').write_text('''func run() {
 var components = URLComponents()
 components.scheme = "https"
 components.host = "private.example"
 components.path = "/api/users/14"
 let url = components.url!
 URLSession.shared.data(from: url)
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert len(result['matches']) == 1
    assert result['matches'][0]['endpoint_path'] == '/api/users/{id}'
    assert 'private.example' not in str(result)


def test_kotlin_jdk_httpurlconnection_static_url_and_method_match_routes(tmp_path):
    (tmp_path/'Client.kt').write_text('''import java.net.URL
import java.net.HttpURLConnection
fun load() {
 val url = URL("https://private.example/api/users/14")
 val connection = url.openConnection() as HttpURLConnection
 connection.requestMethod = "POST"
 connection.getResponseCode()
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('POST', '/api/users/{id}', 'api.java', 1),
    ]})
    assert len(result['matches']) == 1
    assert result['matches'][0]['endpoint_path'] == '/api/users/{id}'
    assert 'private.example' not in str(result)


def test_kotlin_jdk_httpurlconnection_runtime_method_is_unresolved(tmp_path):
    (tmp_path/'Client.kt').write_text('''import java.net.URL
import java.net.HttpURLConnection
fun load(runtimeMethod: String) {
 val url = URL("/api/users")
 val connection = url.openConnection() as HttpURLConnection
 connection.requestMethod = runtimeMethod
 connection.inputStream
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users', 'api.java', 1),
    ]})
    assert result['matches'] == []
    assert any(item['file'] == 'Client.kt' and item['reason'] == 'dynamic or unsupported method'
               for item in result['coverage']['unresolved_calls'])


def test_kotlin_jdk_httpurlconnection_does_not_cross_function_scopes(tmp_path):
    (tmp_path/'Client.kt').write_text('''import java.net.URL
import java.net.HttpURLConnection
fun prepare() { val url = URL("/api/users") }
fun load() {
 val connection = url.openConnection() as HttpURLConnection
 connection.getResponseCode()
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users', 'api.java', 1),
    ]})
    assert result['matches'] == []
    assert any(item['file'] == 'Client.kt' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_java_and_kotlin_url_openstream_calls_match_routes(tmp_path):
    (tmp_path/'JavaClient.java').write_text('''import java.net.URL;
class JavaClient { void load() throws Exception {
 URL url = new URL("https://private.example/api/users/11");
 url.openStream();
} }''')
    (tmp_path/'KotlinClient.kt').write_text('''import java.net.URL
fun load() {
 val url = URL("https://private.example/api/users/12")
 url.openStream()
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.java', 1),
    ]})
    assert {(call['file'], call['path']) for call in result['calls']} == {
        ('JavaClient.java', '/api/users/11'), ('KotlinClient.kt', '/api/users/12'),
    }
    assert len(result['matches']) == 2
    assert 'private.example' not in str(result)


def test_java_and_kotlin_url_openstream_keep_runtime_urls_unresolved(tmp_path):
    (tmp_path/'JavaClient.java').write_text('''import java.net.URL;
class JavaClient { void load(String target) throws Exception {
 URL url = new URL(target);
 url.openStream();
} }''')
    (tmp_path/'KotlinClient.kt').write_text('''import java.net.URL
fun load(target: String) {
 val url = URL(target)
 url.openStream()
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users', 'api.java', 1),
    ]})
    assert result['matches'] == []
    assert {item['file'] for item in result['coverage']['unresolved_calls']
            if item['reason'] == 'dynamic or unsupported URL'} == {'JavaClient.java', 'KotlinClient.kt'}


def test_java_unirest_methods_match_literal_routes(tmp_path):
    (tmp_path/'Client.java').write_text('''import kong.unirest.Unirest;
class Client { void load() {
 Unirest.get("/api/users/21").asString();
 Unirest.request("POST", "/api/users").asString();
} }''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.java', 1), ep('POST', '/api/users', 'api.java', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/21'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 2


def test_java_unirest_keeps_dynamic_request_method_and_url_unresolved(tmp_path):
    (tmp_path/'Client.java').write_text('''import kong.unirest.Unirest;
class Client { void load(String method, String path) {
 Unirest.request(method, path).asString();
 Unirest.get(path).asString();
} }''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users', 'api.java', 1),
    ]})
    assert result['matches'] == []
    assert sum(item['reason'] in {'dynamic or unsupported URL', 'dynamic or unsupported method'}
               for item in result['coverage']['unresolved_calls']) >= 2


def test_java_unirest_default_base_url_composes_with_relative_routes(tmp_path):
    (tmp_path/'Client.java').write_text('''import kong.unirest.Unirest;
class Client { void load() {
 Unirest.config().defaultBaseUrl("https://private.example/api");
 Unirest.get("users/23").asString();
} }''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.java', 1),
    ]})
    assert len(result['matches']) == 1
    assert result['calls'][0]['path'] == '/api/users/23'
    assert 'private.example' not in str(result)


def test_java_unirest_runtime_default_base_keeps_relative_route_unresolved(tmp_path):
    (tmp_path/'Client.java').write_text('''import kong.unirest.Unirest;
class Client { void load(String runtimeBase) {
 Unirest.config().defaultBaseUrl(runtimeBase);
 Unirest.get("users/23").asString();
} }''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.java', 1),
    ]})
    assert result['matches'] == []
    assert any(item['file'] == 'Client.java' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_rust_awc_client_methods_match_routes_without_classifying_other_getters(tmp_path):
    (tmp_path/'client.rs').write_text('''use awc::Client;
async fn load(client: Client) {
 client.get("/api/users/31").send().await.unwrap();
 unrelated.get("/not-http");
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.rs', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/31')]
    assert len(result['matches']) == 1


def test_rust_awc_dynamic_url_remains_unresolved(tmp_path):
    (tmp_path/'client.rs').write_text('''use awc::Client;
async fn load(client: Client, url: &str) {
 client.post(url).send().await.unwrap();
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('POST', '/api/users', 'api.rs', 1),
    ]})
    assert result['matches'] == []
    assert any(item['file'] == 'client.rs' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_java_vertx_webclient_absolute_and_host_path_calls_match_routes(tmp_path):
    (tmp_path/'Client.java').write_text('''import io.vertx.ext.web.client.WebClient;
class Client { WebClient client;
 void load() {
  client.getAbs("https://private.example/api/users/41").send();
  client.post(8080, "localhost", "/api/users").send();
 }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.java', 1), ep('POST', '/api/users', 'api.java', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/41'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 2
    assert 'private.example' not in str(result)


def test_java_vertx_webclient_dynamic_target_stays_unresolved(tmp_path):
    (tmp_path/'Client.java').write_text('''import io.vertx.ext.web.client.WebClient;
class Client { WebClient client;
 void load(String url) { client.getAbs(url).send(); }
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users', 'api.java', 1),
    ]})
    assert result['matches'] == []
    assert any(item['file'] == 'Client.java' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_dynamic_literal_case_slash_and_integer_route_candidates(tmp_path):
    (tmp_path/'client.js').write_text('''
fetch(`/${section}/users`);
fetch('/Users');
fetch('/items/');
fetch('/numbers/-4');
''')
    endpoints = [ep('GET', '/admin/users', 'api.py', 1), ep('GET', '/users', 'api.py', 2),
                 ep('GET', '/items', 'api.py', 3), ep('GET', '/numbers/<int:id>', 'api.py', 4)]
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': endpoints})
    matches = {m['endpoint_line']: m for m in result['matches']}
    assert set(matches) == {1, 2, 3, 4}
    assert all(m['confidence'] == 'inferred' for m in matches.values())
    assert 'dynamic client path segment' in matches[1]['call_note']
    assert 'case behavior' in matches[2]['call_note']
    assert 'trailing slash' in matches[3]['call_note']
    assert 'negative integer' in matches[4]['call_note']


def test_fastapi_nested_router_mounts_reach_client(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'leaf.py').write_text('from fastapi import APIRouter\nrouter = APIRouter(prefix="/v1")\n@router.get("/users")\ndef users(): pass\n')
    (tmp_path/'middle.py').write_text('from fastapi import APIRouter\nfrom leaf import router as child\nrouter = APIRouter(prefix="/internal")\nrouter.include_router(child, prefix="/accounts")\n')
    (tmp_path/'main.py').write_text('from fastapi import FastAPI\nfrom middle import router as child\napp = FastAPI()\napp.include_router(child, prefix="/api")\napp.include_router(child, prefix="/admin")\n')
    (tmp_path/'client.js').write_text('fetch("/api/internal/accounts/v1/users"); fetch("/admin/internal/accounts/v1/users");')
    endpoints = map_api_endpoints(tmp_path)
    result = map_http_clients(tmp_path, endpoints)
    assert {m['endpoint_path'] for m in result['matches']} == {'/api/internal/accounts/v1/users', '/admin/internal/accounts/v1/users'}


def test_fastapi_url_path_for_resolves_unique_named_route(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path / 'routes.py').write_text('''from fastapi import APIRouter
router = APIRouter()
@router.post("/login", name="auth:login")
def login(): pass
''')
    (tmp_path / 'main.py').write_text('''from fastapi import FastAPI
from routes import router
app = FastAPI()
app.include_router(router, prefix="/api")
''')
    (tmp_path / 'client.py').write_text('''from httpx import AsyncClient as HClient
async def login(client: HClient, app):
    return await client.post(app.url_path_for("auth:login"))
''')
    endpoints = map_api_endpoints(tmp_path)
    route = next(endpoint for endpoint in endpoints['endpoints'] if endpoint.get('route_name') == 'auth:login')
    assert route['path'] == '/api/login'
    result = map_http_clients(tmp_path, endpoints)
    assert [(call['method'], call['path']) for call in result['calls']] == [('POST', '/api/login')]
    assert 'binding, origin' not in result['calls'][0].get('note', '')
    assert result['matches'][0]['endpoint_path'] == '/api/login'


def test_fastapi_duplicate_named_routes_remain_unresolved(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path / 'routes.py').write_text('''from fastapi import APIRouter
router = APIRouter()
@router.get("/one", name="same")
def one(): pass
@router.get("/two", name="same")
def two(): pass
''')
    (tmp_path / 'client.py').write_text('''from httpx import AsyncClient
async def load(client: AsyncClient, app):
    return await client.get(app.url_path_for("same"))
''')
    endpoints = map_api_endpoints(tmp_path)
    result = map_http_clients(tmp_path, endpoints)
    assert not result['calls']
    assert any(row['reason'] == 'dynamic or unsupported URL' for row in result['coverage']['unresolved_calls'])


def test_untyped_python_client_parameter_stays_an_inferred_candidate(tmp_path):
    (tmp_path / 'client.py').write_text('''def load(client):
    return client.get("/users")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users', 'api.py', 1)]})
    assert len(result['calls']) == 1
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'binding, origin and trailing slash are not verified' in result['calls'][0]['note']


def test_removing_last_fastapi_mount_invalidates_cached_route(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'routes.py').write_text('router = APIRouter()\n@router.get("/users")\ndef users(): pass\n')
    (tmp_path/'main.py').write_text('from routes import router\napp.include_router(router, prefix="/api")\n')
    first = map_api_endpoints(tmp_path)
    cached = [e for e in first['endpoints'] if e['file'] == 'routes.py']
    assert [e['path'] for e in cached] == ['/api/users']
    (tmp_path/'main.py').write_text('from routes import router\n')
    second = map_api_endpoints(tmp_path, unchanged_endpoints={'routes.py': cached})
    assert [e['path'] for e in second['endpoints'] if e['file'] == 'routes.py'] == ['/users']


def test_aspnet_configurable_convention_prefix_is_inferred_and_refreshed(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'UsersController.cs').write_text('[Route("users")] class UsersController { [HttpGet] public void List() {} }')
    (tmp_path/'Prefix.cs').write_text('class PrefixConvention : IApplicationModelConvention { void Apply() { AttributeRouteModel.CombineAttributeRouteModel(a, b); } }')
    program = tmp_path/'Program.cs'
    program.write_text('services.AddControllers(opt => opt.Conventions.Add(new PrefixConvention(config["Prefix"] ?? "api")));')
    (tmp_path/'client.js').write_text('fetch("/api/users");')
    first = map_api_endpoints(tmp_path)
    matches = map_http_clients(tmp_path, first)['matches']
    assert len(matches) == 1 and matches[0]['confidence'] == 'inferred'
    cached = [e for e in first['endpoints'] if e['file'] == 'UsersController.cs']
    program.write_text('services.AddControllers();')
    second = map_api_endpoints(tmp_path, unchanged_endpoints={'UsersController.cs': cached})
    assert not map_http_clients(tmp_path, second)['matches']
    assert all(not e['path'].startswith('/api/') for e in second['endpoints'])


def test_axum_cross_file_builder_mount_and_incremental_refresh(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'users.rs').write_text('''use axum::Router;
struct UsersRouter;
impl UsersRouter { fn build() -> Router { Router::new().route("/users", get(list)) } }
''')
    app = tmp_path/'main.rs'
    app.write_text('fn main() { Router::new().nest("/api", UsersRouter::build()); }')
    (tmp_path/'client.js').write_text('fetch("/api/users");')
    first = map_api_endpoints(tmp_path)
    matches = map_http_clients(tmp_path, first)['matches']
    assert len(matches) == 1 and matches[0]['confidence'] == 'inferred'
    cached = [e for e in first['endpoints'] if e['file'] == 'users.rs']
    app.write_text('fn main() { Router::new().nest("/v2", UsersRouter::build()); }')
    second = map_api_endpoints(tmp_path, unchanged_endpoints={'users.rs': cached})
    assert not map_http_clients(tmp_path, second)['matches']
    assert any(e['path'] == '/v2/users' and e['confidence'] == 'inferred' for e in second['endpoints'])
    assert all(not e['path'].startswith('/api/') for e in second['endpoints'])


def test_json_contract_comments_preserve_urls_and_match_clients(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'swagger.json').write_text('''// checked-in contract
{"swagger": "2.0", "basePath": "/api", "info": {"url": "https://example.com/a//b"},
 "paths": {"/users": {"get": {}, /* explanation */},},}
''')
    (tmp_path/'openapi.jsonc').write_text('''{"openapi":"3.0.0", "paths":{"/ping":{"get":{},},},}''')
    (tmp_path/'client.js').write_text('fetch("/api/users"); fetch("/ping");')
    result = map_http_clients(tmp_path, map_api_endpoints(tmp_path))
    assert {m['endpoint_path'] for m in result['matches']} == {'/api/users', '/ping'}
    assert all('contract' in m['endpoint_note'] for m in result['matches'])
    assert all(m['evidence_type'] == 'contract-candidate' and m['confidence'] == 'inferred' for m in result['matches'])


def test_openapi_server_overrides_and_multiple_servers(tmp_path):
    import json
    from aletheore.endpoints import map_api_endpoints
    spec = {'openapi':'3.0.0', 'servers':[{'url':'https://secret.example/{version}', 'variables':{'version':{'default':'v1'}}}, {'url':'/v2'}],
            'paths':{'/users':{'get':{}, 'post':{'servers':[{'url':'/write'}]}},
                     '/ping':{'servers':[{'url':'/health'}], 'get':{}, 'trace':{}}}}
    (tmp_path/'openapi.json').write_text(json.dumps(spec))
    (tmp_path/'client.js').write_text('fetch("/v1/users"); fetch("/v2/users"); fetch("/write/users", {method:"POST"}); fetch("/health/ping");')
    endpoints = map_api_endpoints(tmp_path)
    assert {(e['method'],e['path']) for e in endpoints['endpoints']} == {('GET','/v1/users'),('GET','/v2/users'),('POST','/write/users'),('GET','/health/ping'),('TRACE','/health/ping')}
    result = map_http_clients(tmp_path,endpoints)
    assert len(result['matches']) == 4
    assert all(m['evidence_type']=='contract-candidate' for m in result['matches'])
    assert 'secret.example' not in str(result)


def test_openapi_local_path_references_and_unresolved_cycles(tmp_path):
    import json
    from aletheore.endpoints import map_api_endpoints
    spec = {'openapi':'3.1.0', 'components':{'pathItems':{'a/b':{'get':{'operationId':'users'}}, 'cycle':{'$ref':'#/components/pathItems/cycle'}}},
            'paths':{'/users':{'$ref':'#/components/pathItems/a~1b'}, '/cycle':{'$ref':'#/components/pathItems/cycle'}, '/external':{'$ref':'https://example.com/paths.json'}}}
    (tmp_path/'openapi.json').write_text(json.dumps(spec))
    (tmp_path/'client.js').write_text('fetch("/users"); fetch("/cycle"); fetch("/external");')
    endpoints = map_api_endpoints(tmp_path)
    assert {e['path'] for e in endpoints['endpoints'] if e['unresolved']} == {'/cycle','/external'}
    result = map_http_clients(tmp_path, endpoints)
    assert [m['literal_path'] for m in result['matches']] == ['/users']
    assert 'example.com' not in str(endpoints)


def test_openapi_split_contract_refreshes_on_fragment_change(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'openapi.yaml').write_text('openapi: 3.1.0\npaths:\n  /users: {$ref: "parts.yaml#/users"}\n  /outside: {$ref: "../outside.yaml"}\n')
    fragment = tmp_path/'parts.yaml'
    fragment.write_text('users:\n  get: {operationId: users}\n')
    first = map_api_endpoints(tmp_path)
    assert any(e['method']=='GET' and e['contract_reference_files']==['parts.yaml'] for e in first['endpoints'])
    assert any(e['path']=='/outside' and e['unresolved'] for e in first['endpoints'])
    fragment.write_text('users:\n  post: {operationId: users}\n')
    second = map_api_endpoints(tmp_path, unchanged_endpoints={'openapi.yaml':first['endpoints']})
    assert {e['method'] for e in second['endpoints'] if e['path']=='/users'} == {'POST'}


def test_split_contract_survives_air_round_trip_and_fragment_impact(tmp_path):
    from aletheore.evidence import scan_repository, write_evidence, load_evidence
    from aletheore.air_schema import validate_evidence
    from aletheore.change_impact import change_impact
    from aletheore.diff_symbols import FileChange, Hunk
    (tmp_path/'openapi.yaml').write_text('openapi: 3.1.0\npaths:\n  /users: {$ref: "parts.yaml#/users"}\n  /missing: {$ref: "missing.yaml"}\n')
    (tmp_path/'parts.yaml').write_text('users:\n  get: {operationId: users}\n')
    (tmp_path/'client.js').write_text('fetch("/users");')
    evidence = scan_repository(tmp_path, check_vulnerabilities=False, check_licenses=False, scan_git_history=False, check_static_analysis=False)
    assert not validate_evidence(evidence, deep=True)
    write_evidence(evidence,tmp_path)
    saved = load_evidence(tmp_path)
    impact = change_impact(saved,tmp_path,changes=[FileChange('parts.yaml','parts.yaml','modified',[Hunk(1,1,1,1)])])
    assert len(impact['http_clients']) == 1
    assert impact['http_clients'][0]['contract_reference_files'] == ['parts.yaml']
    assert impact['endpoints'][0]['contract_reference_files'] == ['parts.yaml']


def test_contract_diff_reaches_client_without_claiming_handler(tmp_path):
    from aletheore.evidence import scan_repository
    from aletheore.change_impact import change_impact
    from aletheore.diff_symbols import FileChange, Hunk
    (tmp_path/'swagger.json').write_text('{"swagger":"2.0","paths":{"/users":{"get":{"operationId":"listUsers"}}}}')
    (tmp_path/'client.js').write_text('fetch("/users");')
    evidence = scan_repository(tmp_path, check_vulnerabilities=False, check_licenses=False,
                               scan_git_history=False, check_static_analysis=False)
    result = change_impact(evidence, tmp_path, changes=[FileChange('swagger.json','swagger.json','modified',[Hunk(1,1,1,1)])])
    assert len(result['http_clients']) == 1
    assert result['http_clients'][0]['evidence_type'] == 'contract-candidate'
    assert result['endpoints'][0]['handler_mapped'] is False
    assert result['endpoints'][0]['framework'] == 'openapi'


def test_fastapi_settings_prefix_is_inferred_and_conflicts_are_not_guessed(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'routes.py').write_text('router = APIRouter()\n@router.get("/users")\ndef users(): pass\n')
    (tmp_path/'settings.py').write_text('class AppSettings(BaseSettings):\n api_prefix: str = "/api"\n')
    (tmp_path/'main.py').write_text('from routes import router\napp.include_router(router, prefix=settings.api_prefix)\n')
    (tmp_path/'client.js').write_text('fetch("/api/users");')
    endpoints = map_api_endpoints(tmp_path)
    matches = map_http_clients(tmp_path, endpoints)['matches']
    assert len(matches) == 1 and matches[0]['confidence'] == 'inferred'
    assert 'settings default' in matches[0]['endpoint_note']
    full = next(e for e in endpoints['endpoints'] if e['path'] == '/api/users')
    assert full['confidence'] == 'inferred' and 'settings default' in full['note']
    (tmp_path/'other.py').write_text('class OtherSettings(BaseSettings):\n api_prefix: str = "/v2"\n')
    endpoints = map_api_endpoints(tmp_path, unchanged_endpoints={'routes.py': [full]})
    assert not map_http_clients(tmp_path, endpoints)['matches']
    assert next(e for e in endpoints['endpoints'] if e['file'] == 'routes.py')['confidence'] == 'inferred'


def test_fastapi_unknown_outer_prefix_marks_nested_routes_inferred(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path/'routes.py').write_text('router = APIRouter()\n@router.get("/users")\ndef users(): pass\n')
    (tmp_path/'middle.py').write_text('from routes import router as child\nrouter = APIRouter()\nrouter.include_router(child, prefix="/v1")\n')
    (tmp_path/'main.py').write_text('from middle import router\napp.include_router(router, prefix=f"/{version}")\n')
    result = map_api_endpoints(tmp_path)
    route = next(e for e in result['endpoints'] if e['file'] == 'routes.py')
    assert route['path'] == '/v1/users'
    assert route['confidence'] == 'inferred' and 'may be incomplete' in route['note']


def test_supplemental_parser_failure_does_not_abort_scan(tmp_path, monkeypatch):
    import aletheore.http_pattern_engine as extra
    (tmp_path/'client.py').write_text("import requests\nrequests.get('/users')\n")
    def fail(*args, **kwargs):
        raise RuntimeError('internal diagnostic')
    monkeypatch.setattr(extra._FileExtractor, 'run', fail)
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users','api.py',1)]})
    assert result['matches'] and any(s['reason']=='additional client pattern analysis failed' for s in result['coverage']['skipped_files'])
    assert 'internal diagnostic' not in str(result)


def test_component_template_static_links_and_forms_are_candidates(tmp_path):
    (tmp_path/'page.vue').write_text('''<template>
<a href="/users">Users</a>
<form action="/users" method="post"></form>
<a href="/files" download>Download</a>
</template>''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users','api.py',1),ep('POST','/users','api.py',2),ep('GET','/files','api.py',3)]})
    assert {(m['client'],m['method']) for m in result['matches']} == {('HTML link','GET'),('HTML form','POST')}
    assert all(m['confidence']=='inferred' for m in result['matches'])


def test_rtk_builder_alias_from_endpoints_callback(tmp_path):
    (tmp_path/'client.ts').write_text('''const api = createApi({baseQuery: fetchBaseQuery({baseUrl: '/api'}),
 endpoints: (build) => ({ users: build.query({query: () => 'users'}) }) });''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert len(result['matches']) == 1 and result['matches'][0]['client'] == 'build.query'


def test_python_client_instances_and_import_aliases_resolve_literal_base(tmp_path):
    (tmp_path/'client.py').write_text('''import httpx as transport
client = transport.Client(base_url="https://example.org/api")
def load():
 client.get("/users")
async def load_async():
 async with transport.AsyncClient(base_url="/api") as c:
  await c.get("/users")
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert {(x['client'],x['call_line']) for x in result['matches']} == {('client.get',4),('c.get',7)}
    assert all(x['confidence']=='inferred' for x in result['matches'])
    assert 'example.org' not in str(result)


def test_python_client_instance_resolves_checked_in_base_url_setting(tmp_path):
    (tmp_path / 'config.yaml').write_text('API_BASE_URL: "https://private.example/api"\n')
    (tmp_path / 'client.py').write_text('''import httpx
import settings
client = httpx.AsyncClient(base_url=settings.API_BASE_URL)
client.get("users/7")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]
    assert [(match['method'], match['endpoint_path']) for match in result['matches']] == [
        ('GET', '/api/users/{id}'),
    ]
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)


def test_python_client_instance_keeps_runtime_base_url_unresolved(tmp_path):
    (tmp_path / 'client.py').write_text('''import httpx
client = httpx.AsyncClient(base_url=load_runtime_url())
client.get("users")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'URL is not root-relative',
    ]


def test_catchall_can_be_empty_and_remains_inferred(tmp_path):
    (tmp_path/'client.js').write_text('fetch("/files/");')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/files/*path','api.py',1)]})
    assert len(result['matches']) == 1 and result['matches'][0]['confidence'] == 'inferred'


def test_specific_and_fallback_routes_are_both_retained(tmp_path):
    (tmp_path/'client.js').write_text('fetch("/users/me");')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users/:id','api.js',1),ep('GET','/users/me','api.js',2),ep('ANY','/*','api.js',3)]})
    assert {m['endpoint_line'] for m in result['matches']} == {1,2,3}
    assert all(m['ambiguous'] for m in result['matches'])
    assert next(m for m in result['matches'] if m['endpoint_line']==3)['confidence'] == 'inferred'


def test_axios_request_object_applies_instance_and_override_base(tmp_path):
    (tmp_path/'client.ts').write_text('''import axios from 'axios';
const api = axios.create({baseURL: '/v1'});
api.request({url: '/users', method: 'POST'});
axios({baseURL: '/v2', url: '/users', method: 'GET'});
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('POST','/v1/users','api.py',1),ep('GET','/v2/users','api.py',2)]})
    assert {(m['client'],m['literal_path']) for m in result['matches']} == {('api.request','/v1/users'),('axios','/v2/users')}


def test_multiple_calls_on_same_line_do_not_hide_each_other(tmp_path):
    (tmp_path/'client.js').write_text('fetch("/one", {method: dynamic}); client.get("/two");')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/two','api.py',1)]})
    assert len(result['matches']) == 1 and result['matches'][0]['literal_path'] == '/two'
    assert result['matches'][0]['call_column'] > result['coverage']['unresolved_calls'][0]['column']


def test_component_script_columns_are_file_relative(tmp_path):
    (tmp_path/'client.vue').write_text('<script setup>client.get("/api/users")</script>')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/api/users','api.py',1)]})
    assert len(result['matches']) == 1 and result['matches'][0]['call_column'] == 15


def test_same_file_http_wrapper_composes_constant_base_and_method(tmp_path):
    (tmp_path/'client.js').write_text('''const BASE = 'https://example.org/api';
const requests = {
 get: url => superagent.get(`${BASE}${url}`),
 del: url => superagent.del(`${BASE}${url}`),
 post: (url, body) => superagent.post(`${BASE}${url}`, body)
};
requests.get('/users'); requests.del('/users/1'); requests.post('/users', {});
requests.get('users');
''')
    result = map_http_clients(tmp_path, {'checked':True, 'endpoints':[ep('GET','/api/users','api.py',1),ep('DELETE','/api/users/{id}','api.py',2),ep('POST','/api/users','api.py',3)]})
    assert {(m['client'], m['method'], m['endpoint_line']) for m in result['matches']} == {('requests.get','GET',1),('requests.del','DELETE',2),('requests.post','POST',3)}
    assert all(m['confidence']=='inferred' for m in result['matches'])
    assert 'example.org' not in str(result)
    assert any(call['path'] == '/apiusers' for call in result['calls'])


def test_same_file_http_wrapper_suppresses_its_internal_client_call(tmp_path):
    (tmp_path / 'client.js').write_text('''const superagent = require('superagent');
const API_ROOT = 'https://private.example/api';
const requests = { get: url => superagent.get(`${API_ROOT}${url}`) };
requests.get('/users');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert [(call['method'], call['path'], call['line']) for call in result['calls']] == [
        ('GET', '/api/users', 4)]
    assert [(match['method'], match['endpoint_path']) for match in result['matches']] == [
        ('GET', '/api/users')]
    assert result['coverage']['unresolved_calls'] == []
    assert 'private.example' not in str(result)


def test_go_resty_clients_and_execute_are_recognized_without_matching_unrelated_r_objects(tmp_path):
    (tmp_path / 'client.go').write_text('''package sample
import restyAlias "github.com/go-resty/resty/v2"
func run() {
  client := restyAlias.New()
  client.R().Get("https://service.example/users")
  restyAlias.New().R().Post("/users")
  client.R().Execute("DELETE", "/users/42")
  client.R().Execute(dynamicMethod, "/users")
  widget.R().Get("/users")
}
''')
    result = map_http_clients(tmp_path, {'checked':True,'endpoints':[ep('GET','/users','api.py',1), ep('POST','/users','api.py',2), ep('DELETE','/users/{id}','api.py',3)]})
    assert {(m['method'],m['endpoint_path']) for m in result['matches']} == {('GET','/users'),('POST','/users'),('DELETE','/users/{id}')}
    assert all(m['confidence'] == 'inferred' for m in result['matches'])
    assert result['coverage']['unresolved_calls'] == [{'file':'client.go','line':8,'column':3,'symbol':'run','reason':'dynamic or unsupported method'}]


def test_go_retryablehttp_package_and_client_calls_resolve_without_origins(tmp_path):
    (tmp_path/'client.go').write_text('''package client
import retry "github.com/hashicorp/go-retryablehttp"
func load(dynamicURL string) {
  client := retry.NewClient()
  client.Get("https://private.example/api/users/21")
  retry.Post("/api/users", "application/json", nil)
  retry.NewRequest("DELETE", "/api/users/22", nil)
  client.Get(dynamicURL)
  other.Get("/api/users/23")
}''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.go', 1), ep('POST', '/api/users', 'api.go', 2),
        ep('DELETE', '/api/users/{id}', 'api.go', 3),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/21'), ('POST', '/api/users'), ('DELETE', '/api/users/22'),
    }
    assert len(result['matches']) == 3
    assert any(item['reason'] == 'dynamic or unsupported URL' for item in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)


def test_go_resty_set_base_url_resolves_configured_relative_calls(tmp_path):
    (tmp_path / 'settings.json').write_text('{"API_BASE_URL":"https://private.example/api/"}')
    (tmp_path / 'client.go').write_text('''package sample
import resty "github.com/go-resty/resty/v2"
func run(path string) {
  client := resty.New()
  client.SetBaseURL(settings.API_BASE_URL)
  client.R().Get("users/91")
  client.R().Get(path)
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/91')]
    assert [(link['method'], link['endpoint_path']) for link in result['matches']] == [
        ('GET', '/api/users/{id}')]
    assert result['calls'][0]['confidence'] == 'inferred'
    assert 'private.example' not in str(result)
    assert any(item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_go_resty_runtime_set_base_url_keeps_relative_calls_unresolved(tmp_path):
    (tmp_path / 'client.go').write_text('''package sample
import resty "github.com/go-resty/resty/v2"
func run() {
  client := resty.New()
  client.SetBaseURL(runtimeBase)
  client.R().Get("users")
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert any(item['file'] == 'client.go' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_go_fasthttp_package_calls_match_routes_and_respect_import_aliases(tmp_path):
    (tmp_path / 'client.go').write_text('''package client
import fast "github.com/valyala/fasthttp"
func load() {
  var body []byte
  fast.Get(&body, "/api/users/1")
  fast.Post(&body, "/api/users", []byte("{}"))
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})

    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/1'), ('POST', '/api/users'),
    }
    assert len(result['matches']) == 2


def test_python_urllib3_and_stdlib_http_clients_match_routes_without_origins(tmp_path):
    (tmp_path / 'client.py').write_text('''import http.client
import urllib3
from urllib.request import urlopen

pool = urllib3.PoolManager()
connection = http.client.HTTPSConnection("private.example")
pool.request("GET", "/api/users/1")
connection.request("POST", "/api/users")
urlopen("https://private.example/api/users/2")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/1'), ('POST', '/api/users'), ('GET', '/api/users/2'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert 'private.example' not in str(result)


def test_python_urllib_request_objects_keep_explicit_methods(tmp_path):
    (tmp_path / 'client.py').write_text('''from urllib.request import Request, urlopen as open_url
request = Request("https://private.example/api/users/3", method="POST")
open_url(request)
open_url(Request("/api/users/4", method="DELETE"))
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('POST', '/api/users/{id}', 'api.py', 1),
        ep('DELETE', '/api/users/{id}', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('POST', '/api/users/3'), ('DELETE', '/api/users/4'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('POST', '/api/users/{id}'), ('DELETE', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_python_http_wrapper_resolves_literal_callsite_arguments(tmp_path):
    (tmp_path / 'client.py').write_text('''import requests
def load_user(path: str, *, cache: bool = True):
    return requests.get(path)
load_user("/api/users/7")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['line']) for call in result['calls']] == [
        ('GET', '/api/users/7', 4),
    ]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert result['coverage']['unresolved_calls'] == []


def test_python_imported_http_wrapper_resolves_literal_callsite_arguments(tmp_path):
    (tmp_path / 'client_lib.py').write_text('''import requests
def fetch(path: str):
    return requests.get(path)
''')
    (tmp_path / 'app.py').write_text('''from client_lib import fetch as load
import client_lib as api
load("/api/users/8")
api.fetch("/api/users/9")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['file'], call['line']) for call in result['calls']] == [
        ('GET', '/api/users/8', 'app.py', 3),
        ('GET', '/api/users/9', 'app.py', 4),
    ]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert result['coverage']['unresolved_calls'] == []


def test_python_imported_http_wrapper_keeps_dynamic_helper_unresolved(tmp_path):
    (tmp_path / 'client_lib.py').write_text('''import requests
def fetch(path):
    return requests.get(path)
''')
    (tmp_path / 'app.py').write_text('''from client_lib import fetch
fetch(configured_path)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert result['calls'] == []
    assert any(item['file'] == 'app.py' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_java_uri_resolve_composes_jdk_httpclient_path(tmp_path):
    (tmp_path / 'Client.java').write_text('''import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
class Client {
  void load(HttpClient client) {
    HttpRequest request = HttpRequest.newBuilder(
      URI.create("https://private.example/api/").resolve("users/7")).GET().build();
    client.send(request, null);
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/7')]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_dotnet_uri_constructor_composes_httpclient_path(tmp_path):
    (tmp_path / 'Client.cs').write_text('''using System;
using System.Net.Http;
using WebUri = System.Uri;
class Client {
  HttpClient client;
  async Task Load() {
    await client.GetAsync(new WebUri(new WebUri("https://private.example/api/"), "users/8"));
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/8')]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_go_url_joinpath_composes_net_http_client_path(tmp_path):
    (tmp_path / 'client.go').write_text('''package client
import (
  "net/http"
  neturl "net/url"
)
func load() { http.Get(neturl.JoinPath("https://private.example/api", "users", "9")) }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/9', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/9')]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/9'),
    }
    assert 'private.example' not in str(result)


def test_rust_url_join_composes_reqwest_path(tmp_path):
    (tmp_path / 'client.rs').write_text('''use reqwest;
use url::Url as WebUrl;
fn load() {
    reqwest::get(WebUrl::parse("https://private.example/api/").unwrap().join("users/10").unwrap());
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/10', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/10')]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/10'),
    }
    assert 'private.example' not in str(result)


def test_kotlin_ktor_builder_appends_path_segments_to_configured_base(tmp_path):
    (tmp_path / 'client.kt').write_text('''import io.ktor.client.*
import io.ktor.client.request.*
suspend fun load(client: HttpClient, id: Int) {
    client.get { url { takeFrom("https://private.example/api/"); appendPathSegments("users", id) } }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/{param}')]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_php_guzzle_composes_environment_base_with_concatenated_path(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=https://private.example/api\n')
    (tmp_path / 'client.php').write_text('''<?php
use GuzzleHttp\\Client;
$client = new Client();
$client->get(getenv('API_BASE_URL') . '/users/11');
?>
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/11')]
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_javascript_url_constructor_resolves_configured_base_and_dynamic_path(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=https://private.example/v1/\n')
    (tmp_path / 'client.js').write_text('''fetch(new URL(`users/${userId}`, process.env.API_BASE_URL));
fetch(new URL("health", "https://private.example/v1"));
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/v1/users/{id}', 'api.py', 1),
        ep('GET', '/health', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/v1/users/{param}'), ('GET', '/health'),
    }
    assert {(link['method'], link['endpoint_path']) for link in result['matches']} == {
        ('GET', '/v1/users/{id}'), ('GET', '/health'),
    }
    assert 'private.example' not in str(result)


def test_typescript_imported_literal_base_urls_resolve_at_http_call_sites(tmp_path):
    (tmp_path / 'config.ts').write_text('export const API_BASE_URL = "https://private.example/api";\n')
    (tmp_path / 'client.ts').write_text('''import axios from "axios";
import { API_BASE_URL as API_BASE } from "./config";
const api = axios.create({ baseURL: API_BASE });
api.get("users/7");
fetch(`${API_BASE}/users/8`);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('GET', '/api/users/8'),
    }
    assert len(result['matches']) == 2
    assert 'private.example' not in str(result)


def test_python_imported_literal_url_constants_resolve_without_leaking_origin(tmp_path):
    (tmp_path / 'settings.py').write_text('API_BASE_URL = "https://private.example/api"\n')
    (tmp_path / 'client.py').write_text('''import requests
from .settings import API_BASE_URL as BASE
requests.get(BASE + "/users/9")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [('GET', '/api/users/9')]
    assert len(result['matches']) == 1


def test_go_fmt_sprintf_and_literal_concat_paths_resolve_parameters(tmp_path):
    (tmp_path / 'client.go').write_text('''package api
import (
    "fmt"
    "net/http"
)
func load(slug string, commentID int) {
    http.NewRequest("GET", fmt.Sprintf("/api/articles/%s/comments/%d", slug, commentID), nil)
    http.NewRequest("DELETE", "/api/articles/" + slug + "/favorite", nil)
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/articles/{slug}/comments/{id}', 'articles.go', 1),
        ep('DELETE', '/api/articles/{slug}/favorite', 'articles.go', 2),
    ]})
    assert [(call['method'], call['path']) for call in result['calls']] == [
        ('GET', '/api/articles/{param}/comments/{param}'),
        ('DELETE', '/api/articles/{param}/favorite'),
    ]
    assert {(match['method'], match['endpoint_path']) for match in result['matches']} == {
        ('GET', '/api/articles/{slug}/comments/{id}'),
        ('DELETE', '/api/articles/{slug}/favorite'),
    }
    assert all(call['confidence'] == 'inferred' for call in result['calls'])
    assert 'private.example' not in str(result)


def test_go_table_driven_new_requests_resolve_static_method_and_url_fields(tmp_path):
    (tmp_path / 'client.go').write_text('''package api
var requests = []struct { url string; method string; body string }{
    {"/api/articles/", "GET", ""},
    {"/api/articles/7", "PUT", ""},
}
func run() {
    for _, testData := range requests {
        request, err := http.NewRequest(testData.method, testData.url, nil)
        _, _ = request, err
    }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/articles', 'articles.go', 1),
        ep('PUT', '/api/articles/{id}', 'articles.go', 2),
    ]})

    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/articles/'), ('PUT', '/api/articles/7'),
    }
    assert len(result['matches']) == 2
    assert all(match['confidence'] == 'inferred' for match in result['matches'])


def test_java_static_url_constant_import_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'a' / 'Settings.java').parent.mkdir()
    (tmp_path / 'a' / 'Settings.java').write_text('''package a;
public class Settings {
  public static final String API_BASE_URL = "https://private-a.example/api";
}
''')
    (tmp_path / 'b').mkdir()
    (tmp_path / 'b' / 'Settings.java').write_text('''package b;
public class Settings {
  public static final String API_BASE_URL = "https://private-b.example/other";
}
''')
    (tmp_path / 'Client.java').write_text('''import static a.Settings.API_BASE_URL;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
class Client {
  void load(HttpClient client) {
    HttpRequest request = HttpRequest.newBuilder(URI.create(API_BASE_URL + "/users/5")).GET().build();
    client.send(request, null);
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['path'], call['file']) for call in result['calls']} == {('/api/users/5', 'Client.java')}
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_kotlin_imported_url_constant_alias_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'a' / 'Settings.kt').write_text('''package a
const val API_BASE_URL: String = "https://private-a.example/api"
''')
    (tmp_path / 'b').mkdir()
    (tmp_path / 'b' / 'Settings.kt').write_text('''package b
const val API_BASE_URL: String = "https://private-b.example/other"
''')
    (tmp_path / 'Client.kt').write_text('''import a.API_BASE_URL as SERVICE_BASE
import io.ktor.client.*
suspend fun load(client: HttpClient) { client.get(SERVICE_BASE + "/users/6") }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/6' and call['file'] == 'Client.kt' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_go_imported_package_url_constant_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'go.mod').write_text('module example.com/app\n')
    (tmp_path / 'settings').mkdir()
    (tmp_path / 'settings' / 'settings.go').write_text('''package settings
const API_BASE_URL = "https://private-a.example/api"
''')
    (tmp_path / 'other').mkdir()
    (tmp_path / 'other' / 'settings.go').write_text('''package settings
const API_BASE_URL = "https://private-b.example/other"
''')
    (tmp_path / 'client.go').write_text('''package client
import (
    "net/http"
    settings "example.com/app/settings"
)
func load() { http.Get(settings.API_BASE_URL + "/users/7") }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/7' and call['file'] == 'client.go' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_rust_module_url_constant_import_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'settings.rs').write_text('''pub const API_BASE_URL: &str = "https://private-a.example/api/users/9";
''')
    (tmp_path / 'src' / 'other.rs').write_text('''pub const API_BASE_URL: &str = "https://private-b.example/other";
''')
    (tmp_path / 'src' / 'main.rs').write_text('''use crate::settings::API_BASE_URL as SERVICE_URL;
fn load() { reqwest::get(SERVICE_URL); }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/9', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/9' and call['file'] == 'src/main.rs' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_csharp_imported_url_constant_alias_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'a' / 'Settings.cs').write_text('''namespace A;
public class Settings {
  public const string API_BASE_URL = "https://private-a.example/api/users/10";
}
''')
    (tmp_path / 'b').mkdir()
    (tmp_path / 'b' / 'Settings.cs').write_text('''namespace B;
public class Settings {
  public const string API_BASE_URL = "https://private-b.example/other";
}
''')
    (tmp_path / 'Client.cs').write_text('''using System.Net.Http;
using Settings = A.Settings;
class Client {
  private HttpClient client;
  async Task Load() { await client.GetAsync(Settings.API_BASE_URL); }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/10', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/10' and call['file'] == 'Client.cs' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_php_imported_url_constant_class_alias_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'a' / 'Settings.php').write_text('''<?php
namespace A;
class Settings {
    public const API_BASE_URL = \"https://private-a.example/api/users/11\";
}
''')
    (tmp_path / 'b').mkdir()
    (tmp_path / 'b' / 'Settings.php').write_text('''<?php
namespace B;
class Settings {
    public const API_BASE_URL = \"https://private-b.example/other\";
}
''')
    (tmp_path / 'Client.php').write_text('''<?php
use GuzzleHttp\\Client;
use A\\Settings as ApiSettings;
$client = new Client();
$client->get(ApiSettings::API_BASE_URL);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/11', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/11' and call['file'] == 'Client.php' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_ruby_required_module_url_constant_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'a.rb').write_text('''module ApiA
  API_BASE_URL = "https://private-a.example/api"
  USERS_URL = API_BASE_URL + "/users/12"
end
''')
    (tmp_path / 'b.rb').write_text('''module ApiB
  API_BASE_URL = "https://private-b.example/other"
end
''')
    (tmp_path / 'client.rb').write_text('''require 'httparty'
require_relative 'a'
HTTParty.get(ApiA::USERS_URL)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/12', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/12' and call['file'] == 'client.rb' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_cpp_included_header_url_constant_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'a' / 'settings.hpp').write_text('''namespace api {
inline constexpr const char* API_BASE_URL = \"https://private-a.example/api\";
inline constexpr const char* USERS_URL = API_BASE_URL + \"/users/13\";
}
''')
    (tmp_path / 'b').mkdir()
    (tmp_path / 'b' / 'settings.hpp').write_text('''namespace api {
inline constexpr const char* API_BASE_URL = \"https://private-b.example/other\";
inline constexpr const char* USERS_URL = API_BASE_URL + \"/elsewhere\";
}
''')
    (tmp_path / 'client.cpp').write_text('''#include \"a/settings.hpp\"
#include <httplib.h>
void load() {
  httplib::Client client(\"https://private.example\");
  client.Get(api::USERS_URL);
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/13', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/13' and call['file'] == 'client.cpp' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_swift_imported_module_url_constant_disambiguates_duplicate_names(tmp_path):
    (tmp_path / 'Sources' / 'ApiA').mkdir(parents=True)
    (tmp_path / 'Sources' / 'ApiA' / 'Settings.swift').write_text('''public let API_BASE_URL = "https://private-a.example/api/users/14"
''')
    (tmp_path / 'Sources' / 'ApiB').mkdir(parents=True)
    (tmp_path / 'Sources' / 'ApiB' / 'Settings.swift').write_text('''public let API_BASE_URL = "https://private-b.example/other"
''')
    (tmp_path / 'Sources' / 'Client' / 'Client.swift').parent.mkdir(parents=True)
    (tmp_path / 'Sources' / 'Client' / 'Client.swift').write_text('''import Alamofire
import ApiA
func load() { AF.request(ApiA.API_BASE_URL) }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/14', 'api.py', 1),
    ]})
    assert any(call['path'] == '/api/users/14' and call['file'] == 'Sources/Client/Client.swift' for call in result['calls'])
    assert result['matches']
    assert 'private-a.example' not in str(result) and 'private-b.example' not in str(result)


def test_typescript_imported_http_wrapper_resolves_callsite_and_suppresses_helper_body(tmp_path):
    (tmp_path / 'client_lib.ts').write_text('''import axios from "axios";
export function getPath(path: string) {
  return axios.get(path);
}
''')
    (tmp_path / 'app.ts').write_text('''import { getPath as load } from "./client_lib";
load("/api/users/15");
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['file'], call['line']) for call in result['calls']] == [
        ('GET', '/api/users/15', 'app.ts', 2),
    ]
    assert len(result['matches']) == 1
    assert result['coverage']['unresolved_calls'] == []


def test_typescript_imported_http_wrapper_retains_dynamic_callsite_evidence(tmp_path):
    (tmp_path / 'client_lib.ts').write_text('''import axios from "axios";
export function getPath(path: string) { return axios.get(path); }
''')
    (tmp_path / 'app.ts').write_text('''import { getPath } from "./client_lib";
getPath(configuredPath);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert result['calls'] == []
    assert [(item['file'], item['reason']) for item in result['coverage']['unresolved_calls']] == [
        ('app.ts', 'dynamic or unsupported URL'),
    ]


def test_go_imported_http_wrapper_resolves_literal_callsite_and_suppresses_helper_body(tmp_path):
    (tmp_path / 'go.mod').write_text('module example.com/app\n')
    (tmp_path / 'clientlib').mkdir()
    (tmp_path / 'clientlib' / 'client.go').write_text('''package clientlib
import "net/http"
func FetchPath(path string) { http.Get(path) }
''')
    (tmp_path / 'main.go').write_text('''package main
import clientlib "example.com/app/clientlib"
func main() { clientlib.FetchPath("/api/users/16") }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['file']) for call in result['calls']] == [
        ('GET', '/api/users/16', 'main.go'),
    ]
    assert len(result['matches']) == 1
    assert result['coverage']['unresolved_calls'] == []


def test_go_imported_http_wrapper_retains_dynamic_callsite_evidence(tmp_path):
    (tmp_path / 'go.mod').write_text('module example.com/app\n')
    (tmp_path / 'clientlib').mkdir()
    (tmp_path / 'clientlib' / 'client.go').write_text('''package clientlib
import "net/http"
func FetchPath(path string) { http.Get(path) }
''')
    (tmp_path / 'main.go').write_text('''package main
import clientlib "example.com/app/clientlib"
func main() { clientlib.FetchPath(configuredPath) }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert result['calls'] == []
    assert [(item['file'], item['reason']) for item in result['coverage']['unresolved_calls']] == [
        ('main.go', 'dynamic or unsupported URL'),
    ]


def test_rust_imported_http_wrapper_resolves_literal_callsite_and_suppresses_helper_body(tmp_path):
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'client.rs').write_text('''pub async fn fetch_path(path: &str) {
    reqwest::get(path).await;
}
''')
    (tmp_path / 'src' / 'main.rs').write_text('''use crate::client::fetch_path as load;
async fn main() { load("/api/users/17").await; }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert [(call['method'], call['path'], call['file']) for call in result['calls']] == [
        ('GET', '/api/users/17', 'src/main.rs'),
    ]
    assert len(result['matches']) == 1
    assert result['coverage']['unresolved_calls'] == []


def test_rust_imported_http_wrapper_retains_dynamic_callsite_evidence(tmp_path):
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'client.rs').write_text('''pub async fn fetch_path(path: &str) {
    reqwest::get(path).await;
}
''')
    (tmp_path / 'src' / 'main.rs').write_text('''use crate::client::fetch_path;
async fn main() { fetch_path(configured_path).await; }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert result['calls'] == []
    assert [(item['file'], item['reason']) for item in result['coverage']['unresolved_calls']] == [
        ('src/main.rs', 'dynamic or unsupported URL'),
    ]


def test_java_imported_resttemplate_wrapper_resolves_static_callsite(tmp_path):
    (tmp_path / 'Api.java').write_text('''package api;
import org.springframework.web.client.RestTemplate;
public class Api {
  public static Object load(String path, RestTemplate client) {
    return client.getForObject(path, Object.class);
  }
}
''')
    (tmp_path / 'App.java').write_text('''package app;
import static api.Api.load;
import org.springframework.web.client.RestTemplate;
class App {
  void run(RestTemplate client) { load("/api/users/18", client); }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert any(call['method'] == 'GET' and call['path'] == '/api/users/18' and call['file'] == 'App.java'
               for call in result['calls'])
    assert len(result['matches']) == 1
    assert result['coverage']['unresolved_calls'] == []


def test_kotlin_imported_ktor_wrapper_resolves_static_callsite(tmp_path):
    (tmp_path / 'Api.kt').write_text('''package api
import io.ktor.client.HttpClient
import io.ktor.client.request.get
suspend fun loadPath(path: String, client: HttpClient) { client.get(path) }
''')
    (tmp_path / 'App.kt').write_text('''package app
import api.loadPath
import io.ktor.client.HttpClient
suspend fun run(client: HttpClient) { loadPath("/api/users/19", client) }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert any(call['method'] == 'GET' and call['path'] == '/api/users/19' and call['file'] == 'App.kt'
               for call in result['calls'])
    assert len(result['matches']) == 1
    assert result['coverage']['unresolved_calls'] == []


def test_kotlin_imported_ktor_wrapper_retains_dynamic_callsite_as_unresolved(tmp_path):
    (tmp_path / 'Api.kt').write_text('''package api
import io.ktor.client.HttpClient
import io.ktor.client.request.get
suspend fun loadPath(path: String, client: HttpClient) { client.get(path) }
''')
    (tmp_path / 'App.kt').write_text('''package app
import api.loadPath
import io.ktor.client.HttpClient
suspend fun run(path: String, client: HttpClient) { loadPath(path, client) }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert result['calls'] == []
    assert [(item['file'], item['reason']) for item in result['coverage']['unresolved_calls']] == [
        ('App.kt', 'dynamic or unsupported URL')]


def test_ruby_required_module_faraday_wrapper_resolves_callsite(tmp_path):
    (tmp_path / 'api.rb').write_text('''require 'faraday'
module Api
  def self.load(path)
    Faraday.get(path)
  end
end
''')
    (tmp_path / 'client.rb').write_text('''require_relative 'api'
Api.load('/api/users/20')
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert any(call['method'] == 'GET' and call['path'] == '/api/users/20' and call['file'] == 'client.rb'
               for call in result['calls'])
    assert len(result['matches']) == 1


def test_ruby_required_module_faraday_wrapper_keeps_dynamic_callsite_unresolved(tmp_path):
    (tmp_path / 'api.rb').write_text('''require 'faraday'
module Api
  def self.load(path)
    Faraday.get(path)
  end
end
''')
    (tmp_path / 'client.rb').write_text('''require_relative 'api'
Api.load(configured_path)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert result['calls'] == []
    assert [(item['file'], item['reason']) for item in result['coverage']['unresolved_calls']] == [
        ('client.rb', 'dynamic or unsupported URL')]


def test_php_imported_guzzle_function_wrapper_resolves_static_and_dynamic_calls(tmp_path):
    (tmp_path / 'api.php').write_text('''<?php
namespace Api;
use GuzzleHttp\\Client;
function loadPath(string $path, Client $client) { $client->request("GET", $path); }
''')
    (tmp_path / 'client.php').write_text('''<?php
use function Api\\loadPath as loadApiPath;
function run($client) { loadApiPath('/api/users/21', $client); }
function runDynamic($path, $client) { loadApiPath($path, $client); }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert any(call['method'] == 'GET' and call['path'] == '/api/users/21' and call['file'] == 'client.php'
               for call in result['calls'])
    assert len(result['matches']) == 1
    assert any(item['file'] == 'client.php' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_php_guzzle_configured_base_uri_composes_with_relative_path(tmp_path):
    (tmp_path / 'client.php').write_text('''<?php
use GuzzleHttp\\Client;
$client = new Client(['base_uri' => 'https://api.example.test/v1/']);
$client->get('users/23');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/v1/users/{id}', 'api.php', 1),
    ]})
    assert len(result['calls']) == 1
    assert result['calls'][0]['path'] == '/v1/users/23'
    assert len(result['matches']) == 1
    assert 'configured PHP client base URL' in result['calls'][0]['note']


def test_php_guzzle_base_uri_resolves_example_env_and_keeps_dynamic_value_unresolved(tmp_path):
    (tmp_path / '.env.example').write_text('API_ORIGIN=https://api.example.test/v1/\n')
    (tmp_path / 'client.php').write_text('''<?php
use GuzzleHttp\\Client;
$client = new Client(['base_uri' => getenv('API_ORIGIN')]);
$client->get('users');
$other = new Client(['base_uri' => buildApiUrl()]);
$other->get('users');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert [(call['path'], call['client']) for call in result['calls']] == [('/v1/users', '$client->get')]
    assert len(result['coverage']['unresolved_calls']) == 1
    assert result['coverage']['unresolved_calls'][0]['reason'] == 'dynamic or unsupported URL'


def test_php_symfony_create_for_base_uri_composes_request_path(tmp_path):
    (tmp_path / 'client.php').write_text('''<?php
use Symfony\\Contracts\\HttpClient\\HttpClient;
$client = HttpClient::createForBaseUri('https://api.example.test/v2');
$client->request('GET', 'accounts');
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/v2/accounts', 'api.py', 1),
    ]})
    assert len(result['calls']) == 1
    assert result['calls'][0]['path'] == '/v2/accounts'
    assert len(result['matches']) == 1


def test_php_psr18_send_request_matches_imported_psr7_request(tmp_path):
    (tmp_path / 'client.php').write_text('''<?php
use Psr\\Http\\Client\\ClientInterface as ApiClient;
use GuzzleHttp\\Psr7\\Request as ApiRequest;
function loadUsers(ApiClient $client) {
    return $client->sendRequest(new ApiRequest('GET', '/api/users/24'));
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.php', 1),
    ]})
    assert len(result['calls']) == 1
    assert result['calls'][0]['path'] == '/api/users/24'
    assert len(result['matches']) == 1


def test_php_psr18_dynamic_request_remains_unresolved(tmp_path):
    (tmp_path / 'client.php').write_text('''<?php
use Psr\\Http\\Client\\ClientInterface;
use Nyholm\\Psr7\\Request;
function load(ClientInterface $client, $url) {
    return $client->sendRequest(new Request('GET', $url));
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert result['calls'] == []
    assert [(call['reason']) for call in result['coverage']['unresolved_calls']] == ['dynamic or unsupported URL']


def test_swift_imported_urlsession_wrapper_resolves_callsite(tmp_path):
    api = tmp_path / 'Sources' / 'Api'
    app = tmp_path / 'Sources' / 'App'
    api.mkdir(parents=True)
    app.mkdir(parents=True)
    (api / 'Api.swift').write_text('''import Foundation
public func load(_ path: String, session: URLSession) async throws {
    _ = try await session.data(from: URL(string: path)!)
}
''')
    (app / 'App.swift').write_text('''import Foundation
import Api
func run(session: URLSession) async { try? await load("/api/users/22", session: session) }
func runDynamic(_ path: String, session: URLSession) async { try? await load(path, session: session) }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert any(call['method'] == 'GET' and call['path'] == '/api/users/22' and call['file'] == 'Sources/App/App.swift'
               for call in result['calls'])
    assert len(result['matches']) == 1


def test_swift_imported_urlsession_wrapper_keeps_dynamic_callsite_unresolved(tmp_path):
    api = tmp_path / 'Sources' / 'Api'
    app = tmp_path / 'Sources' / 'App'
    api.mkdir(parents=True)
    app.mkdir(parents=True)
    (api / 'Api.swift').write_text('''import Foundation
public func load(_ path: String, session: URLSession) async throws {
    _ = try await session.data(from: URL(string: path)!)
}
''')
    (app / 'App.swift').write_text('''import Foundation
import Api
func run(_ path: String, session: URLSession) async { try? await load(path, session: session) }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert result['calls'] == []
    assert any(item['file'] == 'Sources/App/App.swift' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])


def test_environment_url_examples_resolve_across_python_typescript_and_go(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=https://private.example/api\n')
    (tmp_path / 'client.ts').write_text('fetch(`${process.env.API_BASE_URL}/users/7`);\n')
    (tmp_path / 'client.py').write_text('''import requests
import os
requests.get(os.environ["API_BASE_URL"] + "/users/8")
''')
    (tmp_path / 'client.go').write_text('''package client
import "net/http"
import "os"
func load() { http.Get(os.Getenv("API_BASE_URL") + "/users/9") }
''')
    (tmp_path / 'client.cs').write_text('''using System.Net.Http;
class Api {
  private HttpClient client;
  async Task Load() { await client.GetAsync(Environment.GetEnvironmentVariable("API_BASE_URL") + "/users/10"); }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['file'], call['path']) for call in result['calls']} == {
        ('client.ts', '/api/users/7'), ('client.py', '/api/users/8'), ('client.go', '/api/users/9'),
        ('client.cs', '/api/users/10'),
    }
    assert len(result['matches']) == 4
    assert all(call['confidence'] == 'inferred' for call in result['calls'])
    assert 'private.example' not in str(result)


def test_imported_computed_url_constants_resolve_literal_chains(tmp_path):
    (tmp_path / 'go.mod').write_text('module example.com/shop\n')
    go_api = tmp_path / 'api'
    go_api.mkdir()
    (go_api / 'api.go').write_text('''package api
const API_BASE_URL = "https://private.example/api"
const USERS_URL = API_BASE_URL + "/users/25"
''')
    (tmp_path / 'client.go').write_text('''package main
import (
    "net/http"
    "example.com/shop/api"
)
func run() { http.Get(api.USERS_URL) }
''')
    (tmp_path / 'api.ts').write_text('''export const API_BASE_URL = "https://private.example/api";
export const USERS_URL = API_BASE_URL + "/users/23";
export const DYNAMIC_URL = API_BASE_URL + suffix;
''')
    (tmp_path / 'client.ts').write_text('''import { USERS_URL } from "./api";
fetch(USERS_URL);
fetch(DYNAMIC_URL);
''')
    (tmp_path / 'settings.py').write_text('''API_BASE_URL = "https://private.example/api"
USERS_URL = API_BASE_URL + "/users/24"
''')
    (tmp_path / 'python_client.py').write_text('''import requests
from settings import USERS_URL
requests.get(USERS_URL)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1),
    ]})
    assert {(call['method'], call['path'], call['file']) for call in result['calls']} == {
        ('GET', '/api/users/23', 'client.ts'), ('GET', '/api/users/24', 'python_client.py'),
        ('GET', '/api/users/25', 'client.go')}
    assert len(result['matches']) == 3
    assert any(item['file'] == 'client.ts' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)


def test_ureq_faraday_and_symfony_http_clients_match_routes(tmp_path):
    (tmp_path / 'client.rs').write_text('''use ureq;
fn load() {
    ureq::get("/api/users/1").call().unwrap();
    ureq::request("POST", "/api/users").call().unwrap();
}
''')
    (tmp_path / 'client.rb').write_text('''require "faraday"
Faraday.get("/api/users/2")
''')
    (tmp_path / 'client.php').write_text('''<?php
use Symfony\\Contracts\\HttpClient\\HttpClientInterface;
function load(HttpClientInterface $client) {
    $client->request("GET", "/api/users/3");
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/1'), ('POST', '/api/users'), ('GET', '/api/users/2'), ('GET', '/api/users/3'),
    }
    assert len(result['matches']) == 4



def test_openapi_contract_drift_candidates_include_schema_refs_and_normalize_paths(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path / 'openapi.yaml').write_text("""openapi: 3.1.0
paths:
  /users/{id}:
    get:
      operationId: getUser
      responses:
        '200': {content: {application/json: {schema: {$ref: '#/components/schemas/User'}}}}
  /missing:
    post:
      operationId: createMissing
      requestBody: {content: {application/json: {schema: {$ref: '#/components/schemas/New'}}}}
""")
    (tmp_path / 'routes.py').write_text('''from fastapi import FastAPI
app=FastAPI()
@app.get("/users/<int:id>")
def get_user(id: int): pass
''')
    result = map_api_endpoints(tmp_path)
    drift = result['contract_drift']
    assert drift['checked'] is True
    assert [(x['method'], x['path'], x['operation_id']) for x in drift['contract_without_code']] == [('POST', '/missing', 'createMissing')]
    assert drift['contract_without_code'][0]['request_schema_refs'] == ['#/components/schemas/New']
    assert drift['contract_without_code'][0]['response_schema_refs'] == []
    assert drift['code_without_contract'] == []  # Multiple API owners are not guessed.


def test_contract_drift_with_multiple_specs_avoids_cross_service_absence_claims(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path / 'openapi-public.yaml').write_text('openapi: 3.0.0\npaths:\n  /public: {get: {operationId: public}}\n')
    (tmp_path / 'openapi-admin.yaml').write_text('openapi: 3.0.0\npaths:\n  /admin: {post: {operationId: admin}}\n')
    (tmp_path / 'routes.py').write_text('''from fastapi import FastAPI
app=FastAPI()
@app.get("/public")
def public(): pass
''')
    drift = map_api_endpoints(tmp_path)['contract_drift']
    assert drift['checked'] is True
    assert drift['ambiguous_code_scope'] is True
    assert drift['code_without_contract'] == []
    assert [(item['method'], item['path']) for item in drift['contract_without_code']] == [('POST', '/admin')]


def test_unresolved_contract_refs_make_drift_status_incomplete(tmp_path):
    from aletheore.endpoints import map_api_endpoints
    (tmp_path / 'openapi.yaml').write_text('openapi: 3.0.0\npaths:\n  /users: {$ref: "missing.yaml#/users"}\n')
    drift = map_api_endpoints(tmp_path)['contract_drift']
    assert drift['checked'] is False
    assert drift['reason'] == 'one or more contract references could not be resolved'
    assert drift['unresolved_contract_references'][0]['unresolved'] is True


def test_deeply_nested_data_file_cannot_stop_the_http_client_map(tmp_path):
    from aletheore.http_client_calls import map_http_clients

    (tmp_path / "app.js").write_text("fetch('/health');\n", encoding="utf-8")
    (tmp_path / "settings.json").write_text('{"a":' * 3000 + "1" + "}" * 3000, encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        "a:\n" + "".join(" " * i + "b:\n" for i in range(1, 1500)) + " " * 1500 + "x: 1\n", encoding="utf-8"
    )

    assert isinstance(map_http_clients(tmp_path, {}, set()), dict)


def test_structured_url_values_ignores_nesting_past_the_depth_limit():
    from aletheore.http_client_calls import _MAX_DATA_DEPTH, _structured_url_values

    assert _structured_url_values('{"api": {"base_url": "/v1"}}', ".json")
    nested = "".join('{"k%d":' % i for i in range(_MAX_DATA_DEPTH + 5)) + '{"base_url": "/v1"}' + "}" * (_MAX_DATA_DEPTH + 5)
    assert _structured_url_values(nested, ".json") == {}


def test_ruby_require_relative_reads_each_target_once_and_stops_at_the_cap(tmp_path, monkeypatch):
    from aletheore import http_client_calls

    (tmp_path / "client.rb").write_text("module Client\n  def self.fetch; end\nend\n", encoding="utf-8")
    calls = []
    original = http_client_calls._ruby_module_name

    def counting(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(http_client_calls, "_ruby_module_name", counting)
    (tmp_path / "main.rb").write_text("require_relative 'client'\n" * 5000, encoding="utf-8")

    http_client_calls.map_http_clients(tmp_path, {}, set())

    assert len(calls) <= 1


def test_ruby_module_name_is_found_after_large_prefix(tmp_path):
    from aletheore.http_client_calls import _ruby_module_name

    big = tmp_path / "big.rb"
    big.write_text("#" + ("x" * (2 * 1024 * 1024)) + "\nmodule Late\nend\n", encoding="utf-8")
    assert _ruby_module_name(big).group(1) == "Late"


def test_go_imported_package_constants_declared_in_different_files_both_resolve(tmp_path):
    (tmp_path / 'go.mod').write_text('module example.com/app\n')
    (tmp_path / 'settings').mkdir()
    (tmp_path / 'settings' / 'base.go').write_text('package settings\nconst API_BASE_URL = "https://private-a.example/api"\n')
    (tmp_path / 'settings' / 'other.go').write_text('package settings\nconst LEGACY_BASE_URL = "https://private-b.example/old"\n')
    # The same name in another package makes the repository-wide fallback ambiguous, so only the import can disambiguate.
    (tmp_path / 'other').mkdir()
    (tmp_path / 'other' / 'settings.go').write_text('package other\nconst API_BASE_URL = "https://private-c.example/elsewhere"\n')
    (tmp_path / 'client.go').write_text('''package client
import (
    "net/http"
    settings "example.com/app/settings"
)
func load() { http.Get(settings.API_BASE_URL + "/users/7") }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert any(call['path'] == '/api/users/7' and call['file'] == 'client.go' for call in result['calls'])
    assert 'private-a.example' not in str(result) and 'private-c.example' not in str(result)


def test_go_imported_package_constant_with_conflicting_values_stays_unresolved(tmp_path):
    (tmp_path / 'go.mod').write_text('module example.com/app\n')
    (tmp_path / 'settings').mkdir()
    (tmp_path / 'settings' / 'a.go').write_text('package settings\nconst API_BASE_URL = "https://private-a.example/api"\n')
    (tmp_path / 'settings' / 'b.go').write_text('package settings\nconst API_BASE_URL = "https://private-b.example/other"\n')
    (tmp_path / 'client.go').write_text('''package client
import (
    "net/http"
    settings "example.com/app/settings"
)
func load() { http.Get(settings.API_BASE_URL + "/users/7") }
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users/{id}', 'api.py', 1)]})
    assert not any(call['path'] == '/api/users/7' for call in result['calls'])


def test_javascript_wrapper_imported_through_a_parent_directory_resolves(tmp_path):
    (tmp_path / 'src' / 'api').mkdir(parents=True)
    (tmp_path / 'src' / 'components').mkdir()
    (tmp_path / 'src' / 'api' / 'client.js').write_text('export function getData(path) { return fetch(path); }\n')
    (tmp_path / 'src' / 'components' / 'App.js').write_text(
        "import { getData } from '../api/client';\nexport function load() { return getData('/users/15'); }\n")
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users/{id}', 'api.py', 1)]})
    assert [(call['path'], call['file']) for call in result['calls']] == [('/users/15', 'src/components/App.js')]


def test_javascript_url_constant_imported_through_a_parent_directory_resolves(tmp_path):
    (tmp_path / 'src' / 'config').mkdir(parents=True)
    (tmp_path / 'src' / 'components').mkdir()
    (tmp_path / 'src' / 'config' / 'urls.js').write_text("export const USERS_URL = '/users/15';\n")
    (tmp_path / 'src' / 'components' / 'App.js').write_text(
        "import { USERS_URL } from '../config/urls';\nexport function load() { return fetch(USERS_URL); }\n")
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users/{id}', 'api.py', 1)]})
    assert [(call['path'], call['file']) for call in result['calls']] == [('/users/15', 'src/components/App.js')]


def test_python_urllib3_pool_manager_and_module_requests_match_routes(tmp_path):
    (tmp_path / 'client.py').write_text('''import urllib3 as transport
from urllib3 import PoolManager as Pool
pool = Pool()
pool.request("GET", "/api/users/7")
transport.request("POST", "/api/users")
pool.request("GET", configured_url)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(match['method'], match['endpoint_path']) for match in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert not any(call.get('path') == 'configured_url' for call in result['calls'])


def test_objc_afnetworking_methods_match_and_report_dynamic_urls(tmp_path):
    (tmp_path / 'Client.m').write_text('''#import <AFNetworking/AFNetworking.h>
void load(AFHTTPSessionManager *manager, NSString *configuredURL) {
  [manager GET:@"https://private.example/api/users/7" parameters:nil headers:nil progress:nil success:nil failure:nil];
  [manager POST:@"/api/users" parameters:nil headers:nil progress:nil success:nil failure:nil];
  [manager GET:configuredURL parameters:nil headers:nil progress:nil success:nil failure:nil];
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/7'), ('POST', '/api/users'),
    }
    assert {(match['method'], match['endpoint_path']) for match in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert any(item['file'] == 'Client.m' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)


def test_r_httr2_request_pipelines_match_static_paths_and_surface_dynamic_urls(tmp_path):
    (tmp_path / 'client.R').write_text('''library(httr2)
request("https://private.example/api/users/8") |> req_perform()
request(configured_url) |> req_method("POST") |> req_perform()
request("/api/users") |> req_method("POST") |> req_perform()
request("/api/users/9") |>
  req_method("PUT") |>
  req_perform()
request("/api/not-performed")
req_perform(other_request)
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
        ep('PUT', '/api/users/{id}', 'api.py', 3),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/8'), ('POST', '/api/users'), ('PUT', '/api/users/9'),
    }
    assert {(match['method'], match['endpoint_path']) for match in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'), ('PUT', '/api/users/{id}'),
    }
    assert len([item for item in result['coverage']['unresolved_calls']
                if item['file'] == 'client.R' and item['reason'] == 'dynamic or unsupported URL']) == 1
    assert 'private.example' not in str(result)


def test_clojure_http_client_namespaces_match_static_calls(tmp_path):
    (tmp_path / 'client.clj').write_text('''(clj-http.client/get "https://private.example/api/users/4")
(hato.client/post "/api/users")
(aleph.http/delete "/api/users/4")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
        ep('DELETE', '/api/users/{id}', 'api.py', 3),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/4'), ('POST', '/api/users'), ('DELETE', '/api/users/4'),
    }
    assert {(match['method'], match['endpoint_path']) for match in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'), ('DELETE', '/api/users/{id}'),
    }
    assert 'private.example' not in str(result)


def test_perl_user_agent_constructor_chains_match_static_methods(tmp_path):
    (tmp_path / 'client.pl').write_text('''use LWP::UserAgent;
LWP::UserAgent->new->get("https://private.example/api/users/5");
HTTP::Tiny->new->post("/api/users");
Mojo::UserAgent->new->delete(configured_url);
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/5'), ('POST', '/api/users'),
    }
    assert {(match['method'], match['endpoint_path']) for match in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert any(item['file'] == 'client.pl' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])
    assert 'private.example' not in str(result)


def test_lua_resty_http_request_uri_uses_options_method_and_client_binding(tmp_path):
    (tmp_path / 'client.lua').write_text('''local resty_http = require("resty.http")
local httpc = resty_http.new()
httpc:request_uri("https://private.example/api/users/6")
httpc:request_uri("/api/users", { method = "POST" })
httpc:request_uri(configured_url, { method = "DELETE" })
local unrelated = require("other.http")
local other_client = unrelated.new()
other_client:request_uri("/not-a-request")
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [
        ep('GET', '/api/users/{id}', 'api.py', 1), ep('POST', '/api/users', 'api.py', 2),
    ]})
    assert {(call['method'], call['path']) for call in result['calls']} == {
        ('GET', '/api/users/6'), ('POST', '/api/users'),
    }
    assert {(match['method'], match['endpoint_path']) for match in result['matches']} == {
        ('GET', '/api/users/{id}'), ('POST', '/api/users'),
    }
    assert any(item['file'] == 'client.lua' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])
    assert '/not-a-request' not in str(result)
    assert 'private.example' not in str(result)


def test_text_adapters_resolve_environment_urls_from_example_files_across_languages(tmp_path):
    (tmp_path / '.env.example').write_text('API_URL=/api/users\n')
    fixtures = {
        'perl.pl': '$api_url = $ENV{API_URL}; $ua->get($api_url);',
        'client.cr': 'api_url = ENV["API_URL"]\nclient.get(api_url)',
        'client.nim': 'let api_url = getEnv("API_URL")\nclient.get(api_url)',
        'client.jl': 'api_url = ENV["API_URL"]\nHTTP.get(api_url)',
        'client.R': 'api_url <- Sys.getenv("API_URL")\nhttr::GET(api_url)',
        'client.hs': 'import Network.HTTP.Simple\napi_url <- lookupEnv "API_URL"\nrequest <- parseRequest api_url\nhttpLBS request manager',
        'client.ml': 'let api_url = Sys.getenv "API_URL"\nClient.get api_url',
        'client.clj': '(def api_url (System/getenv "API_URL"))\n(client/get api_url)',
        'client.lua': 'local api_url = os.getenv("API_URL")\nhttp.request(api_url)',
        'client.erl': 'API_URL = os:getenv("API_URL"), httpc:request(get, {API_URL, [], []}).',
        'client.zig': 'const api_url = std.process.getEnvVarOwned(allocator, "API_URL") catch unreachable;\nclient.fetch(.{ .location = api_url });',
        'Client.m': '#import <AFNetworking/AFNetworking.h>\nNSString *api_url = NSProcessInfo.processInfo.environment[@"API_URL"];\n[manager GET:api_url parameters:nil headers:nil progress:nil success:nil failure:nil];',
        'client.pas': 'api_url := GetEnvironmentVariable("API_URL");\nHTTP.Get(api_url);',
        'client.adb': 'api_url : constant String := Ada.Environment_Variables.Value("API_URL");\nAWS.Client.Get(api_url);',
        'client.vb': 'Dim api_url As String = Environment.GetEnvironmentVariable("API_URL")\nclient.GetAsync(api_url)',
        'prolog.pl': 'getenv("API_URL", ApiUrl), http_get(ApiUrl, _).',
    }
    for filename, source in fixtures.items():
        (tmp_path / filename).write_text(source)
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert {(call['file'], call['method'], call['path']) for call in result['calls']} == {
        (filename, 'GET', '/api/users') for filename in fixtures
    }
    assert len(result['matches']) == len(fixtures)
    assert 'API_URL' not in str(result)


def test_text_environment_urls_stay_unresolved_without_unique_example_value(tmp_path):
    (tmp_path / '.env.example').write_text('API_URL=/api/users\n')
    (tmp_path / 'env.example').write_text('API_URL=/internal/users\n')
    (tmp_path / 'client.R').write_text('api_url <- Sys.getenv("API_URL")\nhttr::GET(api_url)')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert result['matches'] == []
    assert [item['reason'] for item in result['coverage']['unresolved_calls']] == [
        'dynamic or unsupported URL',
    ]


def test_tree_sitter_client_adapters_resolve_example_environment_urls(tmp_path):
    (tmp_path / '.env.example').write_text('API_URL=/api/users\n')
    fixtures = {
        'client.js': 'fetch(process.env.API_URL);',
        'client.ts': 'fetch(process.env.API_URL);',
        'client.py': 'import requests\nrequests.get(os.getenv("API_URL"))',
        'client.go': 'package main\nimport "net/http"\nimport "os"\nfunc f(){ http.Get(os.Getenv("API_URL")) }',
        'client.rb': 'require "faraday"\nFaraday.get(ENV.fetch("API_URL"))',
        'client.rs': 'fn f(){ reqwest::get(std::env::var("API_URL").unwrap()); }',
        'client.php': '<?php use Illuminate\\Support\\Facades\\Http; Http::get(getenv("API_URL"));',
        'client.cs': 'class C { async Task F(HttpClient client) { await client.GetAsync(Environment.GetEnvironmentVariable("API_URL")); } }',
        'Client.java': 'class Client { void f() { HttpRequest.newBuilder().uri(URI.create(System.getenv("API_URL"))).GET().build(); } }',
        'Client.kt': 'import io.ktor.client.request.get\nsuspend fun f(client: HttpClient) { client.get(System.getenv("API_URL")) }',
        'Client.swift': 'import Alamofire\nfunc f() { AF.request(ProcessInfo.processInfo.environment["API_URL"]!) }',
        'client.c': 'void f(CURL *c) { curl_easy_setopt(c, CURLOPT_URL, getenv("API_URL")); curl_easy_setopt(c, CURLOPT_HTTPGET, 1L); }',
        'client.cpp': '#include <cpr/cpr.h>\nvoid f(){ cpr::Get(cpr::Url{std::getenv("API_URL")}); }',
    }
    for filename, source in fixtures.items():
        (tmp_path / filename).write_text(source)
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert {(call['file'], call['method'], call['path']) for call in result['calls']} == {
        (filename, 'GET', '/api/users') for filename in fixtures
    }
    assert len(result['matches']) == len(fixtures)
    assert 'API_URL' not in str(result)


def test_text_clients_compose_example_environment_bases_with_static_suffixes(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=/api\n')
    fixtures = {
        'client.pl': 'my $api_url = $ENV{API_BASE_URL} . "/users"; $ua->get($api_url);',
        'client.cr': 'api_url = ENV["API_BASE_URL"] + "/users"\nclient.get(api_url)',
        'client.nim': 'let api_url = getEnv("API_BASE_URL") & "/users"\nclient.get(api_url)',
        'client.R': 'api_url <- paste0(Sys.getenv("API_BASE_URL"), "/users")\nhttr::GET(api_url)',
        'client.ml': 'let api_url = Sys.getenv "API_BASE_URL" ^ "/users"\nClient.get api_url',
        'client.clj': '(def api_url (str (System/getenv "API_BASE_URL") "/users"))\n(client/get api_url)',
        'client.lua': 'local api_url = os.getenv("API_BASE_URL") .. "/users"\nhttp.request(api_url)',
        'client.pas': 'api_url := GetEnvironmentVariable("API_BASE_URL") + "/users";\nHTTP.Get(api_url);',
        'client.adb': 'api_url : constant String := Ada.Environment_Variables.Value("API_BASE_URL") & "/users";\nAWS.Client.Get(api_url);',
        'client.vb': 'Dim api_url As String = Environment.GetEnvironmentVariable("API_BASE_URL") & "/users"\nclient.GetAsync(api_url)',
        'Client.m': '#import <AFNetworking/AFNetworking.h>\nNSString *api_url = [NSProcessInfo.processInfo.environment[@"API_BASE_URL"] stringByAppendingString:@"/users"];\n[manager GET:api_url parameters:nil headers:nil progress:nil success:nil failure:nil];',
    }
    for filename, source in fixtures.items():
        (tmp_path / filename).write_text(source)
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert {(call['file'], call['method'], call['path']) for call in result['calls']} == {
        (filename, 'GET', '/api/users') for filename in fixtures
    }
    assert len(result['matches']) == len(fixtures)
    assert 'API_BASE_URL' not in str(result)


def test_text_clients_resolve_direct_configured_environment_expressions(tmp_path):
    (tmp_path / '.env.example').write_text('API_BASE_URL=/api\n')
    (tmp_path / 'client.R').write_text('library(httr)\nhttr::GET(paste0(Sys.getenv("API_BASE_URL"), "/users"))')
    (tmp_path / 'client.pl').write_text('$ua->get($ENV{API_BASE_URL} . "/users");')
    (tmp_path / 'client.lua').write_text('http.request(os.getenv("API_BASE_URL") .. "/users")')
    (tmp_path / 'client.clj').write_text('(hato.client/get (str (System/getenv "API_BASE_URL") "/users"))')
    (tmp_path / 'dynamic.R').write_text('httr::GET(paste0(Sys.getenv("API_BASE_URL"), dynamic_suffix))')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    expected = {('client.R', 'GET', '/api/users'), ('client.pl', 'GET', '/api/users'),
                ('client.lua', 'GET', '/api/users'), ('client.clj', 'GET', '/api/users')}
    assert {(call['file'], call['method'], call['path']) for call in result['calls']} == expected
    assert len(result['matches']) == len(expected)
    assert any(item['file'] == 'dynamic.R' and item['reason'] == 'dynamic or unsupported URL'
               for item in result['coverage']['unresolved_calls'])
    assert 'API_BASE_URL' not in str(result)


def test_java_jdk_send_with_a_request_whose_url_is_dynamic_is_unresolved_not_a_crash(tmp_path):
    (tmp_path / 'Client.java').write_text('''import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
class Client {
  void load(HttpClient client, String base) throws Exception {
    HttpRequest request = HttpRequest.newBuilder(URI.create(base)).GET().build();
    client.send(request, null);
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/api/users', 'api.py', 1)]})
    assert result['calls'] == []
    assert any(item['file'] == 'Client.java' for item in result['coverage']['unresolved_calls'])


def test_java_jaxrs_file_with_a_bare_get_call_does_not_crash(tmp_path):
    (tmp_path / 'Client.java').write_text('''import jakarta.ws.rs.client.ClientBuilder;
class Client {
  Object get(String key) { return null; }
  void load() {
    get("key");
  }
}
''')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert result['calls'] == []


def test_query_string_after_a_whole_param_segment_keeps_matched_confidence(tmp_path):
    (tmp_path / 'client.js').write_text('function f(id) { return fetch(`/users/${id}?active=1`); }')
    result = map_http_clients(tmp_path, {'checked': True, 'endpoints': [ep('GET', '/users/:id', 'api.js', 1)]})
    assert len(result['matches']) == 1
    assert result['matches'][0]['confidence'] == 'matched'
    assert not any('partially interpolated' in (m.get('call_note') or '') for m in result['matches'])


def test_multi_repo_scan_ignores_routes_that_live_only_in_test_files(tmp_path):
    from aletheore.http_client_calls import map_http_clients_multi_repo

    backend, frontend = tmp_path / 'backend', tmp_path / 'frontend'
    (backend / 'tests').mkdir(parents=True)
    frontend.mkdir()
    (backend / 'tests' / 'fixture_app.py').write_text('''from fastapi import FastAPI
app = FastAPI()
@app.get('/api/fixture')
def fixture():
    return []
''')
    (frontend / 'client.ts').write_text("export function load() { return fetch('/api/fixture'); }\n")

    result = map_http_clients_multi_repo([backend, frontend])

    assert result['matches'] == [] and result['local_matches'] == []
    assert next(r for r in result['repositories'] if r['name'] == 'backend')['endpoints'] == 0
