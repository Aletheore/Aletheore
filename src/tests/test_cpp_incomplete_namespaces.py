import pytest

import aletheore.http_client_calls as http_calls
from aletheore.safe_io import collect_unreadable, reset_unreadable


@pytest.fixture(autouse=True)
def clear_unreadable():
    reset_unreadable()
    yield
    reset_unreadable()


def header(depth, content):
    expression = '(' * depth + '1' + ')' * depth
    return (
        'namespace Outer {\n'
        'const char* API_URL = "/outer";\n'
        f'int value = {expression};\n'
        'namespace Inner {\n'
        f'{content}\n'
        '}\n'
        '}\n'
    )


@pytest.mark.parametrize('depth', [5, 1500])
def test_cpp_constants_require_complete_namespace_collection(tmp_path, depth):
    (tmp_path / 'constants.hpp').write_text(header(depth, 'const char* API_URL = "/inner";'))
    (tmp_path / 'client.cpp').write_text('#include "constants.hpp"\n')
    constants = http_calls._repo_url_constants_and_env(tmp_path, sorted(tmp_path.iterdir()))
    scoped = {key: value for key, value in constants.get('client.cpp', {}).items() if '::' in key}
    if depth == 5:
        assert scoped == {'Outer::API_URL': '/outer', 'Outer::Inner::API_URL': '/inner'}
    else:
        assert scoped == {}
        assert any(item['path'] == 'constants.hpp' for item in collect_unreadable(tmp_path))


@pytest.mark.parametrize('depth', [5, 1500])
def test_cpp_composed_constants_require_complete_namespace_collection(tmp_path, depth):
    (tmp_path / 'constants.hpp').write_text(header(
        depth,
        'const char* BASE_URL = "/base";\n'
        'const char* COMPOSED_URL = BASE_URL + "/users";',
    ))
    (tmp_path / 'client.cpp').write_text('#include "constants.hpp"\n')
    constants = http_calls._repo_url_constants_and_env(tmp_path, sorted(tmp_path.iterdir()))
    scoped = {key: value for key, value in constants.get('client.cpp', {}).items() if '::' in key}
    if depth == 5:
        assert scoped['Outer::Inner::COMPOSED_URL'] == '/base/users'
    else:
        assert scoped == {}


@pytest.mark.parametrize('depth', [5, 1500])
def test_cpp_wrappers_require_complete_namespace_collection(tmp_path, depth):
    (tmp_path / 'api.hpp').write_text(header(
        depth,
        'inline auto send(httplib::Client& client, const char* path) { return client.Get(path); }',
    ))
    name = 'Outer::Inner::send' if depth == 5 else 'Outer::send'
    (tmp_path / 'client.cpp').write_text(
        '#include "api.hpp"\n'
        'namespace Outer {\n'
        'void send(httplib::Client& client, const char* path) {}\n'
        '}\n'
        f'void load(httplib::Client& client) {{ {name}(client, "/real"); }}\n'
    )
    (tmp_path / 'other.hpp').write_text(
        'inline auto fetch(httplib::Client& client, const char* path) { return client.Get(path); }\n'
    )
    (tmp_path / 'other.cpp').write_text(
        '#include "other.hpp"\n'
        'void load(httplib::Client& client) { fetch(client, "/api/other"); }\n'
    )
    result = http_calls.map_http_clients(tmp_path, {'checked': True, 'endpoints': []})
    paths = sorted((call['file'], call['path']) for call in result['calls']
                   if call['file'] in ('client.cpp', 'other.cpp'))
    expected = [('other.cpp', '/api/other')]
    if depth == 5:
        expected.insert(0, ('client.cpp', '/real'))
    else:
        assert any(item['path'] == 'api.hpp' for item in collect_unreadable(tmp_path))
    assert paths == expected


def test_a_constant_from_an_incomplete_file_still_resolves_its_dependents(tmp_path):
    (tmp_path / 'a.hpp').write_text('const char* FINAL_URL = COMPOSED_URL + "/details";\n')
    (tmp_path / 'b.hpp').write_text(header(
        1500,
        'const char* BASE_URL = "/base";\n'
        'const char* COMPOSED_URL = BASE_URL + "/users";',
    ))
    (tmp_path / 'client.cpp').write_text('#include "a.hpp"\n#include "b.hpp"\n')
    constants = http_calls._repo_url_constants_and_env(tmp_path, sorted(tmp_path.iterdir()))
    assert constants['client.cpp']['FINAL_URL'] == '/base/users/details'
