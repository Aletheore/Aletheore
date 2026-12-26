import pytest

from aletheore.http_client_calls import map_http_clients


def scan(tmp_path, source):
    (tmp_path / 'client.py').write_text(source)
    return map_http_clients(tmp_path, {'checked': True, 'endpoints': []})


def test_python_direct_import_aliases_and_client_constructors(tmp_path):
    result = scan(tmp_path, '''from requests import get as fetch_item, Session as RequestSession
from httpx import AsyncClient as Transport, post as send
from aiohttp import ClientSession as AsyncSession
fetch_item('https://example.test/items?token=hidden')
send(url='https://example.test/create')
session = RequestSession()
session.delete('https://example.test/items/1')
async def run():
    async with Transport(base_url='https://example.test/api') as transport:
        await transport.get('/users')
    async with AsyncSession(base_url='https://example.test') as session2:
        await session2.get('/health')
''')
    assert {(c['line'], c['method'], c['path']) for c in result['calls']} == {
        (4, 'GET', '/items'), (5, 'POST', '/create'), (7, 'DELETE', '/items/1'),
        (10, 'GET', '/api/users'), (12, 'GET', '/health'),
    }
    assert 'example.test' not in str(result)
    assert 'token=hidden' not in str(result)


def test_python_keyword_method_and_url_are_not_confused_with_other_args(tmp_path):
    result = scan(tmp_path, '''import requests as transport
transport.request(url='/one', method='PATCH')
transport.request('DELETE', url='/two')
transport.get(timeout=1, url='/three')
transport.request(method='GET', url=runtime_url())
''')
    assert {(c['line'], c['method'], c['path']) for c in result['calls']} == {
        (2, 'PATCH', '/one'), (3, 'DELETE', '/two'), (4, 'GET', '/three'),
    }
    assert [(u['line'], u['method']) for u in result['coverage']['unresolved_calls']] == [(5, 'GET')]


def test_python_unrelated_direct_functions_are_not_http(tmp_path):
    result = scan(tmp_path, '''from requests import get as download
from somewhere import get as lookup
lookup('/items')
cache = {'/items': 2}
cache.get('/items')
download('/items')
''')
    assert [(c['line'], c['method'], c['path']) for c in result['calls']] == [(6, 'GET', '/items')]
    assert result['coverage']['unresolved_calls'] == []


def test_client_calls_query_alias_reuses_existing_air_evidence(tmp_path):
    from aletheore.query import QUERY_FUNCTIONS
    evidence = {
        'repository': {
            'http_clients': scan(tmp_path, "import requests\nrequests.get('/items')"),
            'api_endpoints': {'checked': True, 'endpoints': []},
        }
    }
    original, _ = QUERY_FUNCTIONS['http-clients']
    alias, required = QUERY_FUNCTIONS['client-calls']
    assert not required
    assert alias(evidence, None) == original(evidence, None)
    assert alias(evidence, None)['calls'][0]['path'] == '/items'


def test_path_shaped_dictionary_keys_are_not_http_calls(tmp_path):
    result = scan(tmp_path, '''import requests
payload = {'/key': 2}
payload.get('/key')
unknown.get('/key', None)
requests.get('/key')
''')
    assert [(c['line'], c['method'], c['path']) for c in result['calls']] == [(5, 'GET', '/key')]


def test_rebound_direct_alias_is_not_assumed_http(tmp_path):
    result = scan(tmp_path, '''from requests import get as lookup
from some_module import get as lookup
lookup('/key')
''')
    assert result['calls'] == []


def test_aiohttp_and_httpx_keep_library_specific_base_url_joining(tmp_path):
    result = scan(tmp_path, '''import aiohttp as aio
from aiohttp import ClientSession as Transport
from httpx import AsyncClient
async def run():
    async with aio.ClientSession(base_url='https://example.test/api/') as first:
        await first.get('/users')
    async with Transport(base_url='https://example.test/api/') as second:
        await second.get('users')
    async with AsyncClient(base_url='https://example.test/api/') as third:
        await third.get('/users')
''')
    assert [(c['line'], c['path']) for c in result['calls']] == [
        (6, '/users'), (8, '/api/users'), (10, '/api/users'),
    ]


def test_direct_imports_use_call_scope_not_file_wide_rebinding(tmp_path):
    result = scan(tmp_path, """from requests import get, post
class A:
    def get(self):
        self.get = 1
        return get('/method')
def log(post): pass
def send():
    post('/send')
cache[get('/target').url] = 1
def local():
    from httpx import put as submit
    submit('/local')
submit('/outside')
""")
    assert [(c['line'], c['method'], c['path']) for c in result['calls']] == [
        (5, 'GET', '/method'), (8, 'POST', '/send'),
        (9, 'GET', '/target'), (12, 'PUT', '/local'),
    ]


def test_shadowed_import_in_other_function_does_not_hide_real_call(tmp_path):
    result = scan(tmp_path, """from requests import get
def local():
    get = callback
    get('/not-http')
def outer():
    from httpx import post as get
    def inner():
        get('/closure')
    get('/local')
get('/module')
""")
    assert [(c['line'], c['method'], c['path']) for c in result['calls']] == [
        (8, 'POST', '/closure'), (9, 'POST', '/local'), (10, 'GET', '/module'),
    ]


def test_comprehension_first_iterable_and_defaults_use_outer_scope(tmp_path):
    result = scan(tmp_path, """from requests import get
values = [get('/not-http') for get in get('/iterable')]
func = lambda get=get('/default'): get('/not-http')
def f(get=get('/argument')):
    get('/not-http')
get('/outside')
""")
    assert [(c['line'], c['path']) for c in result['calls']] == [
        (2, '/iterable'), (3, '/default'), (4, '/argument'), (6, '/outside'),
    ]


def test_constructor_aliases_resolve_in_their_own_scope(tmp_path):
    result = scan(tmp_path, """from httpx import Client as Transport
def unrelated(Transport):
    local = Transport()
def send():
    session = Transport(base_url='https://example.test/api')
    session.get('/items')
""")
    assert [(c['line'], c['path']) for c in result['calls']] == [(6, '/api/items')]


def test_relative_import_is_not_a_third_party_http_import(tmp_path):
    result = scan(tmp_path, """from .requests import get
get('/local')
""")
    assert result['calls'] == []
    assert result['coverage']['unresolved_calls'] == []

@pytest.mark.parametrize('body', [
    "for get in handlers:\n    get('/a')",
    "f = lambda get: get('/a')",
    "with thing() as get:\n    get('/a')",
    "try:\n    pass\nexcept Exception as get:\n    get('/a')",
    "[get('/a') for get in handlers]",
    "{get('/a') for get in handlers}",
    "{get('/a'): 1 for get in handlers}",
    "(get('/a') for get in handlers)",
    "match value:\n    case {'handler': get}:\n        get('/a')",
    "match value:\n    case [*get]:\n        get('/a')",
    "match value:\n    case {**get}:\n        get('/a')",
    "def f(*get):\n    get('/a')",
    "def f(**get):\n    get('/a')",
    "def f(get: object):\n    get('/a')",
    "get = callback\nget('/a')",
    "get, other = handlers\nget('/a')",
    "[(get := handler) for handler in handlers]\nget('/a')",
    "def f():\n    global get\n    get = callback\nget('/a')",
])
def test_shadowing_forms_do_not_create_direct_http_calls(tmp_path, body):
    result = scan(tmp_path, "from requests import get\n" + body + "\n")
    assert result['calls'] == []
    assert result['coverage']['unresolved_calls'] == []


def test_read_only_global_and_nonlocal_aliases(tmp_path):
    result = scan(tmp_path, """from requests import get
def module_call():
    global get
    get('/global')
def outer():
    from httpx import post as send
    def inner():
        nonlocal send
        send('/nonlocal')
""")
    assert [(c['line'], c['method'], c['path']) for c in result['calls']] == [
        (4, 'GET', '/global'), (9, 'POST', '/nonlocal'),
    ]


def test_star_import_makes_a_direct_binding_ambiguous(tmp_path):
    result = scan(tmp_path, """from requests import get
from other import *
get('/unknown')
""")
    assert result['calls'] == []


def test_forward_annotation_retains_direct_httpx_type(tmp_path):
    result = scan(tmp_path, """from httpx import AsyncClient as HClient
async def run(transport: 'HClient'):
    await transport.get('/items')
""")
    assert [(c['line'], c['method'], c['path']) for c in result['calls']] == [
        (3, 'GET', '/items'),
    ]
    assert 'binding, origin' not in result['calls'][0]['note']
