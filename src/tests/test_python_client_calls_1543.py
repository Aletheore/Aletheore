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
