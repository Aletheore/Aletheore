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


def paths(result):
    return sorted((c['line'], c['path']) for c in result['calls'])


def test_python_fixed_verb_survives_unpacked_arguments(tmp_path):
    result = scan(tmp_path, 'import requests\nrequests.get(*args)\n')
    assert [u['method'] for u in result['coverage']['unresolved_calls']] == ['GET']


@pytest.mark.parametrize('rest', ['**kwargs', '*args'])
def test_python_unsupported_method_text_is_never_stored(tmp_path, rest):
    result = scan(tmp_path, f"import requests\nrequests.request('https://example.test/private?token=CANARY123', {rest})\n")
    assert 'canary123' not in str(result).lower()


@pytest.mark.parametrize('header,ctor', [('from aiohttp import ClientSession', 'ClientSession'),
                                         ('import aiohttp', 'aiohttp.ClientSession')])
def test_python_positional_aiohttp_base_url(tmp_path, header, ctor):
    result = scan(tmp_path, f"{header}\nasync def f():\n    async with {ctor}('https://example.test/') as s:\n        await s.get('users')\n")
    assert paths(result) == [(4, '/users')]


def test_python_constructed_client_stays_in_its_scope(tmp_path):
    result = scan(tmp_path, '''from requests import Session
def real():
    cache = Session()
    cache.get('/real')
def local(cache):
    cache.get('/not-http', None)
''')
    assert paths(result) == [(4, '/real')]


def test_python_aiohttp_joining_follows_the_binding_not_the_name(tmp_path):
    result = scan(tmp_path, '''import aiohttp, httpx
async def a():
    transport = aiohttp.ClientSession(base_url='https://example.test/api/')
    await transport.get('/one')
async def b():
    transport = httpx.AsyncClient(base_url='https://example.test/api/')
    await transport.get('/two')
''')
    assert paths(result) == [(4, '/one'), (7, '/api/two')]


def test_python_module_and_outer_clients_are_still_seen_from_functions(tmp_path):
    result = scan(tmp_path, '''import requests
session = requests.Session()
def f():
    session.get('/module')
def g():
    global shared
    shared = requests.Session()
def h():
    shared.get('/global')
def outer():
    inner_client = requests.Session()
    def inner():
        inner_client.get('/closure')
''')
    assert paths(result) == [(4, '/module'), (9, '/global'), (13, '/closure')]


def test_python_typed_client_survives_a_syntax_error_elsewhere(tmp_path):
    result = scan(tmp_path, '''from httpx import AsyncClient as Transport
async def f(transport: Transport):
    await transport.get(runtime())
def unfinished(
''')
    assert [u['line'] for u in result['coverage']['unresolved_calls']] == [3]


@pytest.mark.parametrize('rebind', ['if (client := requests.Session()):\n    client.get({u})',
                                    'for client in [requests.Session()]:\n    client.get({u})',
                                    'with requests.Session() as client:\n    client.get({u})'])
def test_python_rebound_dictionary_name_is_not_a_mapping(tmp_path, rebind):
    result = scan(tmp_path, 'import requests\nclient = {}\n' + rebind.format(u="'https://example.test/users'") + '\n')
    assert [c['path'] for c in result['calls']] == ['/users']


def test_python_dictionary_in_one_function_does_not_hide_another(tmp_path):
    result = scan(tmp_path, '''import requests
def a():
    client = {}
    client.get('/key')
def b(client):
    client.get('/users')
''')
    assert paths(result) == [(6, '/users')]


def test_python_direct_constructor_survives_a_syntax_error_elsewhere(tmp_path):
    result = scan(tmp_path, '''from httpx import Client as C
c = C(base_url='https://example.test/api/')
def f():
    return c.get('/two')
def unfinished(
''')
    assert paths(result) == [(4, '/api/two')]


def test_python_shadowed_import_alias_ignored_on_syntax_error(tmp_path):
    result = scan(tmp_path, '''from httpx import Client as C
def f(C):
    c = C()
    return c.get('/not-http', None)
def g():
    C = dict
    c = C()
    return c.get('/also-not-http', None)
def h():
    c = C(base_url='https://example.test/api/')
    return c.get('/real')
def i():
    ignored = [C for C in []]
    c = C(base_url='https://example.test/api/')
    return c.get('/comp-ok')
def outer(C):
    def inner():
        from httpx import Client as C
        c = C(base_url='https://example.test/api/')
        return c.get('/inner-import')
def j():
    from other import Client as C
    c = C()
    return c.get('/other-import', None)
def k():
    class C:
        pass
    c = C()
    return c.get('/local-class', None)
def m():
    def C():
        pass
    c = C()
    return c.get('/local-def', None)
def n(C):
    def inner():
        global C
        c = C(base_url='https://example.test/api/')
        return c.get('/global-ref')
def p():
    return [c.get('/comp-target', None) for c in [C()]]
def unfinished(
''')
    assert paths(result) == [
        (11, '/api/real'),
        (15, '/api/comp-ok'),
        (20, '/api/inner-import'),
        (39, '/api/global-ref'),
    ]


@pytest.mark.parametrize(('pattern', 'alias', 'shadows'), [
    ('C', 'C', True),
    ('[head, *C]', 'C', True),
    ('{"key": value, **C}', 'C', True),
    ('Foo(C)', 'C', True),
    ('Foo(value=C)', 'C', True),
    ('_ as C', 'C', True),
    ('(1 | 2) as C', 'C', True),
    ('[C] | (C,)', 'C', True),
    ('C()', 'C', False),
    ('Foo(C=1)', 'C', False),
    ('C.value', 'C', False),
    ('_', '_', False),
    ('Foo(C=)', 'C', False),
    ('{C.: value}', 'C', False),
    ('{C: value}', 'C', False),
    ('C.', 'C', False),
    ('C(', 'C', False),
])
def test_python_fallback_match_pattern_import_alias(tmp_path, pattern, alias, shadows):
    result = scan(tmp_path, f'''from httpx import Client as {alias}
def f(subject):
    c = {alias}(base_url='https://example.test/api/')
    match subject:
        case {pattern}:
            pass
    return c.get('/match', None)
def unfinished(
''')
    assert paths(result) == ([] if shadows else [(7, '/api/match')])


def test_python_fallback_global_match_capture_rebinds_the_import(tmp_path):
    result = scan(tmp_path, '''from httpx import Client as C
def rebind(subject):
    global C
    match subject:
        case C:
            pass
def f():
    c = C(base_url='https://example.test/api/')
    return c.get('/match', None)
def unfinished(
''')
    assert paths(result) == []


def test_python_fallback_wildcard_import_is_ambiguous(tmp_path):
    result = scan(tmp_path, '''from httpx import Client as C
from other import *
c = C(base_url='https://example.test/api/')
c.get('/wildcard', None)
def unfinished(
''')
    assert result['calls'] == []


def test_python_fallback_module_global_write_invalidates_import(tmp_path):
    result = scan(tmp_path, '''from httpx import Client as C
def reset():
    global C
    C = object()
def f():
    c = C(base_url='https://example.test/api/')
    return c.get('/rebound', None)
def unfinished(
''')
    assert result['calls'] == []


def test_python_fallback_def_at_byte_zero_does_not_collide_with_module(tmp_path):
    result = scan(tmp_path, '''def f():
    c = C(base_url='https://example.test/api/')
    return c.get('/late-import')
from httpx import Client as C
def unfinished(
''')
    assert paths(result) == [(3, '/api/late-import')]


def test_python_fallback_class_header_and_module_class_shadow(tmp_path):
    result = scan(tmp_path, '''from httpx import Client as C
class Base:
    C = dict
    class Sub(object):
        c = C()
class C:
    pass
def f():
    c = C()
    return c.get('/shadowed-by-module-class', None)
def unfinished(
''')
    assert result['calls'] == []


def test_python_fallback_global_read_without_write_keeps_import(tmp_path):
    result = scan(tmp_path, '''from httpx import Client as C
def read():
    global C
    c = C(base_url='https://example.test/api/')
    return c.get('/ok')
def unfinished(
''')
    assert paths(result) == [(5, '/api/ok')]


def test_python_comments_are_not_positional_arguments(tmp_path):
    result = scan(tmp_path, '''import aiohttp, requests
from requests import get
s = aiohttp.ClientSession(
    # options
    base_url='https://example.test/api/'
)
s.get('users')
get(
    # where
    '/a')
requests.request(
    # verb
    'PUT', '/b')
''')
    assert paths(result) == [(7, '/api/users'), (8, '/a'), (11, '/b')]


def test_python_malformed_base_url_does_not_stop_the_scan(tmp_path):
    result = scan(tmp_path, '''import aiohttp, requests
s = aiohttp.ClientSession('https://[')
s.get('/users')
requests.get('/ok')
''')
    assert (4, '/ok') in paths(result)


def test_python_dictionary_read_beside_a_client_of_the_same_name(tmp_path):
    result = scan(tmp_path, '''import httpx
def f():
    client = httpx.Client()
def g():
    client = {'/users': 1}
    return client.get('/users')
''')
    assert result['calls'] == []


def test_python_class_body_client_does_not_replace_the_module_client(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
class A:
    client = httpx.Client(base_url='https://example.test/inside')
    first = client.get('/a')
    def method(self):
        return client.get('/b')
''')
    assert paths(result) == [(5, '/inside/a'), (7, '/module/b')]


def test_python_method_default_value_sees_the_class_client(tmp_path):
    result = scan(tmp_path, '''import httpx
class A:
    client = httpx.Client(base_url='https://example.test/inside')
    def method(self, value=client.get('/a')):
        return value
''')
    assert paths(result) == [(4, '/inside/a')]


def test_python_method_default_edge_cases_follow_python_scope(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
class A:
    client = httpx.Client(base_url='https://example.test/inside')
    def method(self, *, kw: object = client.get('/kw'),
               fn=lambda x=client.get('/lam-default'): client.get('/lam-body'),
               client=client.get('/shadow')):
        return client.get('/body')
''')
    assert paths(result) == [
        (5, '/inside/kw'),
        (6, '/inside/lam-default'),
        (6, '/module/lam-body'),
        (7, '/inside/shadow'),
        (8, '/body'),
    ]


def test_python_comprehension_in_a_method_default_skips_the_class_client(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
class A:
    client = httpx.Client(base_url='https://example.test/inside')
    def method(self, a=[client.get('/list') for _ in [0]],
               b={client.get('/set') for _ in [0]},
               c={k: client.get('/dict') for k in [0]},
               d=(client.get('/gen') for _ in [0]),
               e=[v for v in client.get('/first')],
               f=[v for w in [0] for v in client.get('/second')],
               g=[v for v in [0] if client.get('/cond')]):
        return a
''')
    assert paths(result) == [
        (5, '/module/list'),
        (6, '/module/set'),
        (7, '/module/dict'),
        (8, '/module/gen'),
        (9, '/inside/first'),
        (10, '/module/second'),
        (11, '/module/cond'),
    ]


@pytest.mark.parametrize('comprehension', ['[client for client in items]', '{client for client in items}',
                                           '{client: 1 for client in items}', 'list(client for client in items)'])
def test_python_comprehension_variable_does_not_hide_the_module_client(tmp_path, comprehension):
    result = scan(tmp_path, f'''import httpx
client = httpx.Client(base_url='https://example.test/module')
def f(items):
    {comprehension}
    return client.get('/a')
''')
    assert paths(result) == [(5, '/module/a')]


def test_python_comprehension_variable_is_not_the_module_client(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
[client.get('/a') for client in items]
def f(items):
    return [client.get('/b') for client in items]
''')
    assert not {path for _, path in paths(result)} & {'/module/a', '/module/b'}


def test_python_first_comprehension_iterable_sees_the_outer_client(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
def f():
    return [client for client in client.get('/a')]
''')
    assert paths(result) == [(4, '/module/a')]


def test_python_walrus_in_a_comprehension_still_binds_in_the_function(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
def f(items):
    [client := item for item in items]
    return client.get('/a')
''')
    assert '/module/a' not in {path for _, path in paths(result)}


def test_python_class_base_uses_the_enclosing_client(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
class A(type(client.get('/base'))):
    client = httpx.Client(base_url='https://example.test/inside')
''')
    assert paths(result) == [(3, '/module/base')]


def test_python_class_header_and_nested_class_bases_use_enclosing_scope(tmp_path):
    result = scan(tmp_path, '''import httpx
client = httpx.Client(base_url='https://example.test/module')
class A(metaclass=client.get('/meta')):
    client = httpx.Client(base_url='https://example.test/inside')
class Outer:
    client = httpx.Client(base_url='https://example.test/outer')
    class Inner(client.get('/nested')):
        client = httpx.Client(base_url='https://example.test/inner')
''')
    assert paths(result) == [(3, '/module/meta'), (7, '/outer/nested')]
