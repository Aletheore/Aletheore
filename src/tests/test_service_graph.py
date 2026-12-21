from pathlib import Path

import pytest
from aletheore.service_graph import build_service_graph


def evidence(calls=(), routes=(), *, calls_checked=True, routes_checked=True):
    return {'scan_state':{'commit':'123'}, 'repository':{'http_clients':{'checked':calls_checked,'calls':list(calls)},
      'api_endpoints':{'checked':routes_checked,'endpoints':list(routes)}}}


def test_cross_repository_candidates_preserve_provenance_and_ambiguity(tmp_path):
    call = {'file':'frontend.js','line':3,'symbol':'load','method':'GET','path':'/users/12','client':'fetch',
            'source':'tree-sitter','confidence':'matched'}
    route = {'file':'api.py','line':8,'method':'GET','path':'/users/{id}'}
    entries = [(tmp_path/'web',evidence([call])), (tmp_path/'one',evidence(routes=[route])), (tmp_path/'two',evidence(routes=[route]))]
    result = build_service_graph(entries)
    assert len(result['services']) == 3 and len(result['dependencies']) == 2 and len(result['candidates']) == 2
    assert all(e['confidence'] == 'inferred' and e['ambiguous'] and e['service_identity'] == 'not established' for e in result['candidates'])
    assert {Path(e['target_repository']).name for e in result['candidates']} == {'one','two'}


def test_service_graph_does_not_invent_links_from_unchecked_routes(tmp_path):
    call = {'file':'f.js','line':1,'symbol':None,'method':'GET','path':'/users','client':'fetch', 'source':'tree-sitter','confidence':'matched'}
    route = {'file':'api.py','line':1,'method':'GET','path':'/users'}
    result = build_service_graph([(tmp_path/'one',evidence([call])),(tmp_path/'two',evidence(routes=[route],routes_checked=False))])
    assert result['candidates'] == []
    assert result['services'][1]['routes_checked'] is False
    with pytest.raises(ValueError):
        build_service_graph([(tmp_path/'one',evidence()),(tmp_path/'one',evidence())])


def test_service_graph_ignores_unchecked_client_evidence(tmp_path):
    call = {'file':'f.js','line':1,'symbol':None,'method':'GET','path':'/users','client':'fetch','source':'tree-sitter','confidence':'matched'}
    route = {'file':'api.py','line':1,'method':'GET','path':'/users'}
    graph = build_service_graph([(tmp_path/'one',evidence([call],calls_checked=False)),(tmp_path/'two',evidence(routes=[route]))])
    assert graph['candidates'] == [] and graph['services'][0]['calls_checked'] is False


def test_service_graph_preserves_contract_provenance(tmp_path):
    call = {'file':'f.js','line':1,'symbol':None,'method':'GET','path':'/users','client':'fetch','source':'tree-sitter','confidence':'matched'}
    route = {'file':'swagger.json','line':1,'method':'GET','path':'/users','framework':'openapi'}
    graph = build_service_graph([(tmp_path/'one',evidence([call])),(tmp_path/'two',evidence(routes=[route]))])
    assert graph['candidates'][0]['match_evidence_type'] == 'contract-candidate'
    assert graph['candidates'][0]['endpoint_framework'] == 'openapi'


def test_service_graph_links_grpc_client_calls_to_remote_proto_contracts(tmp_path):
    client = evidence()
    client['repository']['api_protocol_clients'] = {'checked': True, 'grpc_calls': [
        {'file': 'client.py', 'line': 8, 'column': 12, 'receiver': 'stub', 'method': 'getUserAsync', 'rpc': 'getUserAsync'}]}
    provider = evidence(routes=[{'protocol': 'rpc', 'framework': 'protobuf', 'method': 'RPC', 'path': '/users.v1.Users/GetUser',
                                 'operationId': 'users.v1.Users.GetUser', 'service': 'users.v1.Users',
                                 'file': 'users.proto', 'line': 4}])
    second_provider = evidence(routes=[{'protocol': 'rpc', 'framework': 'protobuf', 'method': 'RPC', 'path': '/accounts.v1.Accounts/GetUser',
                                        'operationId': 'accounts.v1.Accounts.GetUser', 'service': 'accounts.v1.Accounts',
                                        'file': 'accounts.proto', 'line': 9}])
    result = build_service_graph([(tmp_path / 'client', client), (tmp_path / 'provider', provider),
                                  (tmp_path / 'second-provider', second_provider)])

    candidates = [candidate for candidate in result['candidates'] if candidate['evidence_type'] == 'cross-service-grpc-candidate']
    edge = candidates[0]
    assert len(candidates) == 2 and all(candidate['ambiguous'] for candidate in candidates)
    assert edge['call_file'] == 'client.py'
    assert edge['contract_file'] == 'users.proto'
    assert edge['rpc'] == 'users.v1.Users.GetUser'
    assert edge['confidence'] == 'inferred'
    assert result['dependencies'][0]['evidence_type'] == 'cross-service-grpc-candidate'


def test_service_graph_uses_generated_grpc_receiver_type_to_narrow_remote_service(tmp_path):
    client = evidence()
    client['repository']['api_protocol_clients'] = {'checked': True, 'grpc_calls': [
        {'file': 'client.py', 'line': 8, 'column': 12, 'receiver': 'stub', 'method': 'GetUser',
         'rpc': 'accounts.v1.Accounts.GetUser', 'service_hint': 'accounts.v1.Accounts'}]}
    first = evidence(routes=[{'protocol': 'rpc', 'framework': 'protobuf', 'method': 'RPC',
                              'operationId': 'users.v1.Users.GetUser', 'service': 'users.v1.Users',
                              'file': 'users.proto', 'line': 4}])
    selected = evidence(routes=[{'protocol': 'rpc', 'framework': 'protobuf', 'method': 'RPC',
                                 'operationId': 'accounts.v1.Accounts.GetUser', 'service': 'accounts.v1.Accounts',
                                 'file': 'accounts.proto', 'line': 9}])

    result = build_service_graph([(tmp_path / 'client', client), (tmp_path / 'users', first),
                                  (tmp_path / 'accounts', selected)])

    candidates = [candidate for candidate in result['candidates']
                  if candidate['evidence_type'] == 'cross-service-grpc-candidate']
    assert len(candidates) == 1
    assert candidates[0]['target_repository'].replace('\\', '/').endswith('/accounts')
    assert candidates[0]['service_identity'] == 'generated-client-type-candidate'


def test_service_graph_does_not_promote_unique_grpc_method_name_to_identity(tmp_path):
    client = evidence()
    client['repository']['api_protocol_clients'] = {'checked': True, 'grpc_calls': [
        {'file': 'client.go', 'line': 8, 'column': 12, 'receiver': 'client', 'method': 'Lookup', 'rpc': 'Lookup'}]}
    provider = evidence(routes=[{'protocol': 'rpc', 'framework': 'protobuf', 'method': 'RPC',
                                'operationId': 'catalog.v1.Catalog.Lookup', 'service': 'catalog.v1.Catalog',
                                'file': 'catalog.proto', 'line': 4}])

    result = build_service_graph([(tmp_path / 'client', client), (tmp_path / 'provider', provider)])

    candidate = next(edge for edge in result['candidates']
                     if edge['evidence_type'] == 'cross-service-grpc-candidate')
    assert candidate['ambiguous'] is True
    assert candidate['service_identity'] == 'not established'
    assert 'service identity' in candidate['note']


def test_service_graph_links_graphql_and_websocket_calls_to_remote_contracts(tmp_path):
    client = evidence()
    client['repository']['http_clients'].update({
        'websocket_calls': [
                {'file': 'client.ts', 'line': 2, 'column': 12, 'path': '/ws/users', 'method': 'WEBSOCKET', 'client': 'WebSocket client', 'source': 'websocket-client-pattern'},
                {'file': 'client.ts', 'line': 3, 'column': 12, 'path': '/ws/missing', 'method': 'WEBSOCKET', 'client': 'WebSocket client', 'source': 'websocket-client-pattern'},
        ], 'websocket_matches': [],
    })
    client['repository']['api_protocol_clients'] = {'checked': True, 'graphql_calls': [
        {'file': 'client.ts', 'line': 5, 'operation': 'QUERY', 'field': 'user'},
        {'file': 'client.ts', 'line': 6, 'operation': 'QUERY', 'field': 'missing'},
        {'file': 'client.ts', 'line': 7, 'operation': 'MUTATION', 'field': 'update'},
    ], 'graphql_matches': []}
    graphql_provider = evidence(routes=[
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': None, 'path': '',
         'operation': 'mutation', 'field': 'update', 'handler': 'update', 'file': 'schema.graphql', 'line': 2},
    ])
    websocket_provider = evidence(routes=[{'method': 'WEBSOCKET', 'path': '/ws/users', 'framework': 'starlette',
                                           'file': 'server.py', 'line': 4}])

    result = build_service_graph([(tmp_path / 'client', client), (tmp_path / 'graphql', graphql_provider),
                                  (tmp_path / 'websocket', websocket_provider)])

    graphql = next(candidate for candidate in result['candidates'] if candidate['evidence_type'] == 'cross-service-graphql-candidate')
    graphql_mutation = next(candidate for candidate in result['candidates']
                            if candidate['evidence_type'] == 'cross-service-graphql-candidate' and candidate['operation'] == 'MUTATION')
    websocket = next(candidate for candidate in result['candidates'] if candidate['evidence_type'] == 'cross-service-websocket-candidate')
    assert graphql['field'] == 'user' and graphql['contract_handler'] == 'Query.user'
    assert graphql_mutation['field'] == 'update' and graphql_mutation['contract_handler'] == 'update'
    assert websocket['endpoint_path'] == '/ws/users' and websocket['endpoint_method'] == 'WEBSOCKET'
    assert [call['field'] for call in result['unmatched_graphql_calls']] == ['missing']
    assert [call['path'] for call in result['unmatched_websocket_calls']] == ['/ws/missing']


def test_map_http_clients_cli_accepts_multiple_roots_and_emits_json(tmp_path, monkeypatch):
    import json
    from typer.testing import CliRunner
    from aletheore.cli import app
    import aletheore.http_client_calls as http_client_calls

    frontend, backend = tmp_path / 'frontend', tmp_path / 'backend'
    frontend.mkdir()
    backend.mkdir()
    monkeypatch.setattr(http_client_calls, 'map_http_clients_multi_repo', lambda roots: {
        'checked': True, 'repositories': [{'name': 'frontend'}, {'name': 'backend'}],
        'calls': [], 'matches': [], 'coverage': [],
    })

    result = CliRunner().invoke(app, ['map-http-clients', str(frontend), str(backend), '--json'])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['repositories'] == [{'name': 'frontend'}, {'name': 'backend'}]


def test_service_graph_reports_unmatched_calls_and_incomplete_targets(tmp_path):
    call = {'file':'f.js','line':1,'symbol':None,'method':'GET','path':'/users','client':'fetch','source':'tree-sitter','confidence':'matched'}
    route = {'file':'api.py','line':1,'method':'GET','path':'/other'}
    graph = build_service_graph([(tmp_path/'one',evidence([call])),(tmp_path/'two',evidence(routes=[route])),(tmp_path/'three',evidence(routes_checked=False))])
    assert len(graph['unmatched_calls']) == 1
    unmatched = graph['unmatched_calls'][0]
    assert unmatched['literal_path'] == '/users' and unmatched['target_coverage_incomplete']
    assert unmatched['target_repositories_checked'] == 1
    assert not unmatched['local_candidate']


def test_service_graph_reports_revision_and_dirty_scan_uncertainty(tmp_path):
    entries = [(tmp_path/str(i), evidence()) for i in range(5)]
    for _, item in entries:
        item['scan_state']['dirty'] = False
    entries[2][1]['scan_state']['dirty'] = True
    states = [{'commit':'456','dirty':False}, {'commit':'123','dirty':True},
              {'commit':'123','dirty':False}, {'commit':'123','dirty':False},
              {'commit':None,'dirty':None}]
    services = build_service_graph(entries, current_states=states)['services']
    assert [s['freshness'] for s in services] == ['different_commit', 'uncommitted_changes',
                                                    'uncommitted_changes', 'same_commit_clean', 'unknown']
    assert services[2]['scan_dirty'] is True and services[0]['current_commit'] == '456'
    with pytest.raises(ValueError):
        build_service_graph(entries, current_states=[])


def test_scanned_repositories_reach_service_graph_command(tmp_path):
    import json
    import subprocess
    from typer.testing import CliRunner
    from aletheore.cli import app
    from aletheore.evidence import scan_repository, write_evidence

    web, api = tmp_path/'web', tmp_path/'api'
    for root in (web, api):
        root.mkdir()
    (web/'client.js').write_text('fetch("/api/users/42");')
    (api/'app.py').write_text('from flask import Flask\napp = Flask(__name__)\n@app.get("/api/users/<int:id>")\ndef get_user(id): return id\n')
    for root in (web, api):
        subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(root), 'add', '.'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(root), '-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'fixture'], check=True, capture_output=True)
        item = scan_repository(root, check_vulnerabilities=False, check_licenses=False,
                               scan_git_history=False, check_static_analysis=False)
        write_evidence(item, root)
    (web/'client.js').write_text('fetch("/api/users/43");')
    result = CliRunner().invoke(app, ['service-graph', str(web), str(api), '--json'])
    assert result.exit_code == 0, result.output
    graph = json.loads(result.output)
    assert len(graph['candidates']) == 1
    assert graph['candidates'][0]['confidence'] == 'inferred'
    assert graph['candidates'][0]['call_file'] == 'client.js'
    assert graph['services'][0]['freshness'] == 'uncommitted_changes'
