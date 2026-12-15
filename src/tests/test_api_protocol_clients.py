from aletheore.api_protocol_clients import map_grpc_clients
from aletheore.api_protocols import extract_proto_rpc_operations


def test_grpc_client_calls_link_to_matching_proto_contracts(tmp_path):
    proto = 'syntax = "proto3";\npackage accounts.v1;\nservice Accounts {\n rpc GetUser (GetUserRequest) returns (GetUserResponse);\n}\n'
    endpoints = {'checked': True, 'endpoints': extract_proto_rpc_operations(proto, 'accounts.proto')}
    (tmp_path / 'client.py').write_text('import grpc\nchannel = grpc.insecure_channel(endpoint)\nstub = AccountsStub(channel)\nuser = stub.GetUser(request)\n')

    result = map_grpc_clients(tmp_path, endpoints)

    assert len(result['grpc_calls']) == 1
    assert result['grpc_calls'][0]['method'] == 'GetUser'
    assert result['grpc_matches'][0]['service'] == 'accounts.v1.Accounts'
    assert result['grpc_matches'][0]['rpc'] == 'accounts.v1.Accounts.GetUser'
    assert result['grpc_matches'][0]['evidence_type'] == 'contract-candidate'
    assert result['grpc_matches'][0]['confidence'] == 'inferred'


def test_grpc_same_method_across_services_stays_ambiguous(tmp_path):
    proto = 'service First { rpc Lookup (Request) returns (Response); }\nservice Second { rpc Lookup (Request) returns (Response); }\n'
    endpoints = {'checked': True, 'endpoints': extract_proto_rpc_operations(proto, 'services.proto')}
    (tmp_path / 'client.go').write_text('import "google.golang.org/grpc"\nfunc call(client *Client) { client.Lookup(ctx, request) }\n')

    result = map_grpc_clients(tmp_path, endpoints)

    assert len(result['grpc_matches']) == 2
    assert all(match['ambiguous'] for match in result['grpc_matches'])
