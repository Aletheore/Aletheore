import pytest

from aletheore.api_protocol_clients import map_grpc_clients
from aletheore.api_protocols import extract_proto_rpc_operations
from aletheore.api_protocols import extract_graphql_operations
from aletheore.api_protocol_clients import map_graphql_clients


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


def test_grpc_unique_method_without_generated_service_type_keeps_identity_unestablished(tmp_path):
    proto = 'service Catalog { rpc Lookup (Request) returns (Response); }\n'
    endpoints = {'checked': True, 'endpoints': extract_proto_rpc_operations(proto, 'catalog.proto')}
    (tmp_path / 'client.go').write_text('''import "google.golang.org/grpc"
func call(client *Client) { client.Lookup(ctx, request) }
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert len(result['grpc_matches']) == 1
    assert result['grpc_matches'][0]['ambiguous'] is True
    assert result['grpc_matches'][0]['service_identity'] == 'not-established'
    assert result['grpc_matches'][0]['confidence'] == 'inferred'


@pytest.mark.parametrize(('suffix', 'source'), [
    ('.py', 'import grpc\nclient.Lookup(request)\n'),
    ('.js', "const grpc = require('grpc');\nclient.Lookup(request);\n"),
    ('.ts', "import { Client } from 'grpc';\nclient.Lookup(request);\n"),
    ('.go', 'import "google.golang.org/grpc"\nclient.Lookup(ctx, request)\n'),
    ('.java', 'import io.grpc.Channel;\nclient.Lookup(request);\n'),
    ('.kt', 'import io.grpc.Channel\nclient.Lookup(request)\n'),
    ('.rs', 'use tonic::Request;\nclient.Lookup(request);\n'),
    ('.rb', "require 'grpc'\nclient.Lookup(request)\n"),
    ('.cs', 'using Grpc.Core;\nclient.LookupAsync(request);\n'),
    ('.swift', 'import GRPC\nclient.Lookup(request)\n'),
    ('.cpp', '#include <grpcpp/grpcpp.h>\nclient->Lookup(request);\n'),
    ('.dart', "import 'package:grpc/grpc.dart';\nclient.Lookup(request);\n"),
])
def test_grpc_method_only_candidates_never_establish_service_identity(tmp_path, suffix, source):
    (tmp_path / ('client' + suffix)).write_text(source)
    endpoints = {'checked': True, 'endpoints': [
        {'protocol': 'rpc', 'framework': 'protobuf', 'method': 'RPC',
         'handler': 'first.v1.Users.Lookup', 'operationId': 'first.v1.Users.Lookup',
         'service': 'first.v1.Users', 'file': 'first.proto', 'line': 1},
        {'protocol': 'rpc', 'framework': 'protobuf', 'method': 'RPC',
         'handler': 'second.v1.Users.Lookup', 'operationId': 'second.v1.Users.Lookup',
         'service': 'second.v1.Users', 'file': 'second.proto', 'line': 1},
    ]}
    result = map_grpc_clients(tmp_path, endpoints)
    assert len(result['grpc_calls']) == 1
    assert result['grpc_calls'][0]['service_identity'] == 'not-established'
    assert len(result['grpc_matches']) == 2
    assert all(match['ambiguous'] is True for match in result['grpc_matches'])
    assert all(match['service_identity'] == 'not-established' for match in result['grpc_matches'])


def test_grpc_generated_receiver_type_narrows_same_method_contract_candidates(tmp_path):
    proto = 'service First { rpc Lookup (Request) returns (Response); }\nservice Second { rpc Lookup (Request) returns (Response); }\n'
    endpoints = {'checked': True, 'endpoints': extract_proto_rpc_operations(proto, 'services.proto')}
    (tmp_path / 'client.py').write_text('''import grpc
first = FirstStub(channel)
first.Lookup(request)
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert len(result['grpc_matches']) == 1
    assert result['grpc_matches'][0]['service'] == 'First'
    assert result['grpc_matches'][0]['ambiguous'] is False
    assert result['grpc_calls'][0]['service_hint'] == 'First'


def test_grpc_go_generated_constructor_binds_service_with_same_method_names(tmp_path):
    catalog_proto = 'package catalog.v1; service Catalog { rpc Lookup (Request) returns (Response); }'
    identity_proto = 'package identity.v1; service Identity { rpc Lookup (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(catalog_proto, 'catalog.proto')
        + extract_proto_rpc_operations(identity_proto, 'identity.proto')}
    (tmp_path / 'client.go').write_text('''package client
import (
  "google.golang.org/grpc"
  catalogpb "example.com/gen/catalog/v1"
)
func load(conn *grpc.ClientConn) {
  catalog := catalogpb.NewCatalogClient(conn)
  catalog.Lookup(ctx, request)
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert len(result['grpc_matches']) == 1
    assert result['grpc_matches'][0]['service'] == 'catalog.v1.Catalog'
    assert result['grpc_matches'][0]['ambiguous'] is False
    assert result['grpc_calls'][0]['service_hint'] == 'catalog.v1.Catalog'


def test_grpc_go_package_import_disambiguates_same_service_and_rpc_names(tmp_path):
    orders = '''package orders.v1;
option go_package = "example.com/gen/orders;orderspb";
service Users { rpc Lookup (Request) returns (Response); }
'''
    billing = '''package billing.v1;
option go_package = "example.com/gen/billing;billingpb";
service Users { rpc Lookup (Request) returns (Response); }
'''
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'orders.proto')
        + extract_proto_rpc_operations(billing, 'billing.proto')}
    (tmp_path / 'client.go').write_text('''package client
import (
  "google.golang.org/grpc"
  orderspb "example.com/gen/orders"
  billingpb "example.com/gen/billing"
)
func load(conn *grpc.ClientConn) {
  orders := orderspb.NewUsersClient(conn)
  billing := billingpb.NewUsersClient(conn)
  orders.Lookup(ctx, request)
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert len(result['grpc_matches']) == 1
    assert result['grpc_matches'][0]['service'] == 'orders.v1.Users'
    assert result['grpc_matches'][0]['ambiguous'] is False
    assert result['grpc_calls'][-1]['service_hint'] == 'orders.v1.Users'


def test_grpc_java_package_import_disambiguates_same_service_and_rpc_names(tmp_path):
    orders = '''package orders.v1;
option java_package = "com.example.orders";
service Users { rpc Lookup (Request) returns (Response); }
'''
    billing = '''package billing.v1;
option java_package = "com.example.billing";
service Users { rpc Lookup (Request) returns (Response); }
'''
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'orders.proto')
        + extract_proto_rpc_operations(billing, 'billing.proto')}
    (tmp_path / 'Client.java').write_text('''import com.example.orders.UsersGrpc;
class Client {
  void load(Channel channel, Request request) {
    UsersGrpc.UsersBlockingStub client = UsersGrpc.newBlockingStub(channel);
    client.lookup(request);
  }
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('lookup', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_kotlin_coroutine_stub_import_disambiguates_same_service_and_rpc_names(tmp_path):
    orders = '''package orders.v1;
option java_package = "com.example.orders";
service Users { rpc Lookup (Request) returns (Response); }
'''
    billing = '''package billing.v1;
option java_package = "com.example.billing";
service Users { rpc Lookup (Request) returns (Response); }
'''
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'orders.proto')
        + extract_proto_rpc_operations(billing, 'billing.proto')}
    (tmp_path / 'Client.kt').write_text('''import com.example.orders.UsersGrpcKt.UsersCoroutineStub as OrdersClient
fun load(channel: Channel, request: Request) {
    val client = OrdersClient(channel)
    client.lookup(request)
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('lookup', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_swift_service_client_type_narrows_rpc_candidates(tmp_path):
    greeting = 'package greeting.v1; service GreetingService { rpc SayHello (Request) returns (Response); }'
    status = 'package status.v1; service StatusService { rpc SayHello (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(greeting, 'greeting.proto')
        + extract_proto_rpc_operations(status, 'status.proto')}
    (tmp_path / 'Client.swift').write_text('''import GRPCCore
func load(raw: GRPCClient, request: Request) async throws {
    let greeting = GreetingService.Client(wrapping: raw)
    try await greeting.sayHello(request)
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('sayHello', 'greeting.v1.GreetingService'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('greeting.v1.GreetingService', False),
    ]


def test_grpc_csharp_namespace_import_disambiguates_same_service_and_rpc_names(tmp_path):
    orders = '''package orders.v1;
option csharp_namespace = "Example.Orders";
service Users { rpc Lookup (Request) returns (Response); }
'''
    billing = '''package billing.v1;
option csharp_namespace = "Example.Billing";
service Users { rpc Lookup (Request) returns (Response); }
'''
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'orders.proto')
        + extract_proto_rpc_operations(billing, 'billing.proto')}
    (tmp_path / 'Client.cs').write_text('''using Example.Orders;
class Client {
  void Load() {
    var client = new Users.UsersClient(channel);
    client.LookupAsync(request);
  }
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('LookupAsync', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_python_generated_module_import_disambiguates_same_service_names(tmp_path):
    orders = 'package orders.v1; service Users { rpc Lookup (Request) returns (Response); }'
    billing = 'package billing.v1; service Users { rpc Lookup (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'protos/orders.proto')
        + extract_proto_rpc_operations(billing, 'protos/billing.proto')}
    (tmp_path / 'client.py').write_text('''import grpc
from protos.orders_pb2_grpc import UsersStub as OrdersStub
client = OrdersStub(channel)
client.Lookup(request)
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('Lookup', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_rust_tonic_module_import_disambiguates_same_service_names(tmp_path):
    orders = 'package orders.v1; service Users { rpc Lookup (Request) returns (Response); }'
    billing = 'package billing.v1; service Users { rpc Lookup (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'orders.proto')
        + extract_proto_rpc_operations(billing, 'billing.proto')}
    (tmp_path / 'client.rs').write_text('''use tonic::transport::Channel;
use orders::v1::users_client::UsersClient as OrdersClient;
fn load(channel: Channel) {
    let client = OrdersClient::new(channel);
    client.lookup(request);
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('lookup', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_typescript_generated_import_disambiguates_same_service_names(tmp_path):
    orders = 'package orders.v1; service Users { rpc Lookup (Request) returns (Response); }'
    billing = 'package billing.v1; service Users { rpc Lookup (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'protos/orders.proto')
        + extract_proto_rpc_operations(billing, 'protos/billing.proto')}
    (tmp_path / 'client.ts').write_text('''import { UsersClient as OrdersClient } from "./protos/orders_grpc_pb";
const client = new OrdersClient("localhost:50051", credentials);
client.lookup(request);
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('lookup', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_cpp_qualified_stub_binds_duplicate_service_names(tmp_path):
    orders = 'package orders.v1; service Users { rpc Lookup (Request) returns (Response); }'
    billing = 'package billing.v1; service Users { rpc Lookup (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'orders.proto')
        + extract_proto_rpc_operations(billing, 'billing.proto')}
    (tmp_path / 'client.cpp').write_text('''#include <grpcpp/grpcpp.h>
#include "orders.grpc.pb.h"
void load() {
  auto stub = orders::v1::Users::NewStub(channel);
  stub->Lookup(request, &response);
}
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('Lookup', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_ruby_generated_stub_binds_duplicate_service_names(tmp_path):
    orders = 'package orders.v1; service Users { rpc Lookup (Request) returns (Response); }'
    billing = 'package billing.v1; service Users { rpc Lookup (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'protos/orders.proto')
        + extract_proto_rpc_operations(billing, 'protos/billing.proto')}
    (tmp_path / 'client.rb').write_text('''require 'grpc'
require 'protos/orders_services_pb'
client = Orders::V1::Users::Stub.new('localhost:50051', :this_channel_is_insecure)
client.lookup(request)
''')

    result = map_grpc_clients(tmp_path, endpoints)

    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('lookup', 'orders.v1.Users'),
    ]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False),
    ]


def test_grpc_client_calls_are_retained_without_a_local_proto_file(tmp_path):
    (tmp_path / 'client.py').write_text('import grpc\nstub.GetUser(request)\n')

    result = map_grpc_clients(tmp_path, {'checked': True, 'endpoints': []})

    assert result['grpc_calls'][0]['method'] == 'GetUser'
    assert result['grpc_matches'] == []


def test_graphql_tagged_operations_link_root_fields_to_schema(tmp_path):
    schema = 'type Query { user(id: ID!): User account: Account }\ntype Mutation { updateUser(id: ID!): User }\n'
    endpoints = {'checked': True, 'endpoints': extract_graphql_operations(schema, 'schema.graphql')}
    (tmp_path / 'client.ts').write_text('''import { gql } from "graphql-tag";
const document = gql`query LoadUser { selected: user(id: "1") { id } account { id } }
mutation EditUser { updateUser(id: "1") { id } }`;
''')

    result = map_graphql_clients(tmp_path, endpoints)

    assert {(call['operation'], call['field']) for call in result['graphql_calls']} == {
        ('QUERY', 'user'), ('QUERY', 'account'), ('MUTATION', 'updateUser')}
    assert len(result['graphql_matches']) == 3
    assert all(match['evidence_type'] == 'contract-candidate' for match in result['graphql_matches'])
    assert {match['source'] for match in result['graphql_matches']} == {'graphql-tag'}


def test_graphql_operation_file_links_with_schema_root_renames(tmp_path):
    schema = 'schema { query: ReadRoot }\ntype ReadRoot { status: String }'
    endpoints = {'checked': True, 'endpoints': extract_graphql_operations(schema, 'schema.graphql')}
    (tmp_path / 'client.graphql').write_text('query Status { status }')

    result = map_graphql_clients(tmp_path, endpoints)

    assert result['graphql_matches'][0]['contract_handler'] == 'ReadRoot.status'


def test_graphql_directives_and_variable_defaults_do_not_become_root_fields(tmp_path):
    schema = 'type Query { user(id: ID!): User }'
    endpoints = {'checked': True, 'endpoints': extract_graphql_operations(schema, 'schema.graphql')}
    (tmp_path / 'client.graphql').write_text('query LoadUser($id: ID! = "1") { user(id: $id) @include(if: true) { id } }')

    result = map_graphql_clients(tmp_path, endpoints)

    assert [(call['operation'], call['field']) for call in result['graphql_calls']] == [('QUERY', 'user')]


def test_graphql_root_fields_resolve_local_named_fragments_with_cycle_protection(tmp_path):
    schema = 'type Query { user: User account: Account status: String }'
    endpoints = {'checked': True, 'endpoints': extract_graphql_operations(schema, 'schema.graphql')}
    (tmp_path / 'client.graphql').write_text('''query LoadUser { ...UserFields }
fragment UserFields on Query { user ...SharedFields }
fragment SharedFields on Query { account ...UserFields }
''')

    result = map_graphql_clients(tmp_path, endpoints)

    assert {(call['operation'], call['field']) for call in result['graphql_calls']} == {
        ('QUERY', 'user'), ('QUERY', 'account')}
    assert {match['field'] for match in result['graphql_matches']} == {'user', 'account'}


def test_graphql_imported_fragments_resolve_transitively_and_report_missing_imports(tmp_path):
    schema = 'type Query { user: User account: Account }'
    endpoints = {'checked': True, 'endpoints': extract_graphql_operations(schema, 'schema.graphql')}
    (tmp_path / 'fragments').mkdir()
    (tmp_path / 'client.graphql').write_text('''#import "fragments/UserFields.graphql"
#import "missing.graphql"
query LoadUser { ...UserFields }
''')
    (tmp_path / 'fragments' / 'UserFields.graphql').write_text('''#import "Shared.graphql"
fragment UserFields on Query { user ...SharedFields }
''')
    (tmp_path / 'fragments' / 'Shared.graphql').write_text('fragment SharedFields on Query { account }')

    result = map_graphql_clients(tmp_path, endpoints)

    assert {(call['operation'], call['field']) for call in result['graphql_calls']} == {
        ('QUERY', 'user'), ('QUERY', 'account')}
    assert {match['field'] for match in result['graphql_matches']} == {'user', 'account'}
    assert result['graphql_coverage']['unresolved_imports'] == [
        {'file': 'client.graphql', 'reference': 'missing.graphql', 'reason': 'imported document is missing or excluded'}]


def test_graphql_fragment_spreads_resolve_unique_repository_definitions_without_import_comments(tmp_path):
    (tmp_path / 'client.graphql').write_text('query LoadUser { ...UserFields }')
    (tmp_path / 'fragments').mkdir()
    (tmp_path / 'fragments' / 'user.graphql').write_text('fragment UserFields on Query { user account }')
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': [
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY', 'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY', 'handler': 'Query.account', 'file': 'schema.graphql', 'line': 2},
    ]})
    assert {(call['field'], call['operation']) for call in result['graphql_calls']} == {
        ('user', 'QUERY'), ('account', 'QUERY'),
    }
    assert len(result['graphql_matches']) == 2
    assert result['graphql_coverage']['unresolved_imports'] == []


def test_graphql_duplicate_repository_fragment_names_remain_unresolved(tmp_path):
    (tmp_path / 'client.graphql').write_text('query LoadUser { ...UserFields }')
    (tmp_path / 'one.graphql').write_text('fragment UserFields on Query { user }')
    (tmp_path / 'two.graphql').write_text('fragment UserFields on Query { account }')
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert result['graphql_calls'] == []
    assert result['graphql_coverage']['unresolved_imports'] == [
        {'file': 'client.graphql', 'reference': 'UserFields', 'reason': 'ambiguous fragment name across repository'}]


def test_graphql_fragments_in_source_templates_resolve_across_files(tmp_path):
    (tmp_path / 'client.ts').write_text('''import { gql } from "graphql-tag";
import { UserFields } from "./fragments";
export const query = gql`query LoadUser { ...UserFields } ${UserFields}`;
''')
    (tmp_path / 'fragments.ts').write_text('''import { gql } from "graphql-tag";
export const UserFields = gql`fragment UserFields on Query { user account }`;
''')
    endpoints = {'checked': True, 'endpoints': [
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY', 'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY', 'handler': 'Query.account', 'file': 'schema.graphql', 'line': 2},
    ]}

    result = map_graphql_clients(tmp_path, endpoints)

    assert {(call['file'], call['field'], call['operation']) for call in result['graphql_calls']} == {
        ('client.ts', 'user', 'QUERY'), ('client.ts', 'account', 'QUERY'),
    }
    assert {match['field'] for match in result['graphql_matches']} == {'user', 'account'}


def test_graphql_named_source_import_disambiguates_duplicate_fragment_names(tmp_path):
    (tmp_path / 'queries').mkdir()
    (tmp_path / 'fragments').mkdir()
    (tmp_path / 'queries' / 'client.ts').write_text('''import { UserFields as UserSelection } from '../fragments/user';
const query = gql`query LoadUser { ...UserSelection }`;
''')
    (tmp_path / 'fragments' / 'user.ts').write_text('''export const UserFields = gql`fragment UserFields on Query { user }`;
''')
    (tmp_path / 'fragments' / 'account.ts').write_text('''export const UserFields = gql`fragment UserFields on Query { account }`;
''')
    (tmp_path / 'unbound.graphql').write_text('query Unbound { ...UserFields }')
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': [
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.account', 'file': 'schema.graphql', 'line': 2},
    ]})
    assert [(call['file'], call['field']) for call in result['graphql_calls']] == [
        ('queries/client.ts', 'user')]
    assert [(match['call_file'], match['field']) for match in result['graphql_matches']] == [
        ('queries/client.ts', 'user')]
    assert result['graphql_coverage']['unresolved_imports'] == [
        {'file': 'unbound.graphql', 'reference': 'UserFields',
         'reason': 'ambiguous fragment name across repository'}]


def test_graphql_named_source_import_follows_barrel_reexports(tmp_path):
    (tmp_path / 'queries').mkdir()
    (tmp_path / 'fragments').mkdir()
    (tmp_path / 'queries' / 'client.ts').write_text('''import { UserFields as UserSelection } from '../fragments';
const query = gql`query LoadUser { ...UserSelection }`;
''')
    (tmp_path / 'fragments' / 'index.ts').write_text("export { UserFields } from './user-fields';\n")
    (tmp_path / 'fragments' / 'user-fields.ts').write_text(
        'export const UserFields = gql`fragment UserFields on Query { user }`;\n')
    (tmp_path / 'fragments' / 'other.ts').write_text(
        'export const UserFields = gql`fragment UserFields on Query { account }`;\n')
    (tmp_path / 'cycle-a.ts').write_text("export { UserFields } from './cycle-b';\n")
    (tmp_path / 'cycle-b.ts').write_text("export { UserFields } from './cycle-a';\n")
    (tmp_path / 'queries' / 'cycle-client.ts').write_text('''import { UserFields } from '../cycle-a';
const query = gql`query Cycle { ...UserFields }`;
''')
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': [
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.account', 'file': 'schema.graphql', 'line': 2},
    ]})
    assert [(call['file'], call['field']) for call in result['graphql_calls']] == [
        ('queries/client.ts', 'user')]
    assert [(match['call_file'], match['field']) for match in result['graphql_matches']] == [
        ('queries/client.ts', 'user')]
    assert not any(call['file'] == 'queries/cycle-client.ts' for call in result['graphql_calls'])


def test_graphql_named_source_import_resolves_standalone_graphql_file(tmp_path):
    (tmp_path / 'client.ts').write_text('''import { UserFields } from './user-fields.graphql';
const query = gql`query LoadUser { ...UserFields }`;
''')
    (tmp_path / 'user-fields.graphql').write_text(
        'fragment UserFields on Query { user }\n')
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': [
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
    ]})
    assert [(call['file'], call['field']) for call in result['graphql_calls']] == [
        ('client.ts', 'user')]


def test_graphql_default_import_resolves_unique_fragments_and_default_barrels(tmp_path):
    (tmp_path / 'fragments').mkdir()
    (tmp_path / 'client.ts').write_text('''import UserFields from './user-fields.graphql';
const query = gql`query Direct { ...UserFields }`;
''')
    (tmp_path / 'user-fields.graphql').write_text(
        'fragment UserFields on Query { user }\n')
    (tmp_path / 'fragments' / 'index.ts').write_text(
        "export { AccountFields as default } from './account-fields';\n")
    (tmp_path / 'fragments' / 'account-fields.ts').write_text(
        'export const AccountFields = gql`fragment AccountFields on Query { account }`;\n')
    (tmp_path / 'barrel-client.ts').write_text('''import AccountSelection from './fragments';
const query = gql`query ThroughBarrel { ...AccountSelection }`;
''')
    (tmp_path / 'ambiguous.graphql').write_text('''fragment One on Query { user }
fragment Two on Query { account }
''')
    (tmp_path / 'ambiguous-client.ts').write_text('''import AnyFragment from './ambiguous.graphql';
const query = gql`query Ambiguous { ...AnyFragment }`;
''')
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': [
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.account', 'file': 'schema.graphql', 'line': 2},
    ]})
    assert {(call['file'], call['field']) for call in result['graphql_calls']} == {
        ('client.ts', 'user'), ('barrel-client.ts', 'account')}


def test_graphql_schema_type_blocks_are_not_reported_as_client_operations(tmp_path):
    (tmp_path / 'schema.graphql').write_text('''type Query {
  user: User
  account: Account
}
''')
    (tmp_path / 'client.graphql').write_text('query LoadUser { user { id } }')
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': []})
    assert [(call['file'], call['field']) for call in result['graphql_calls']] == [('client.graphql', 'user')]


def test_graphql_client_document_after_two_megabytes_is_scanned(tmp_path):
    (tmp_path / 'client.graphql').write_text(
        '#' + ('x' * (2 * 1024 * 1024)) + '\nquery LoadUser { user { id } }',
        encoding='utf-8',
    )
    result = map_graphql_clients(tmp_path, {'checked': True, 'endpoints': [
        {'protocol': 'graphql', 'framework': 'graphql_schema', 'method': 'QUERY',
         'handler': 'Query.user', 'file': 'schema.graphql', 'line': 1},
    ]})
    assert [(call['file'], call['field']) for call in result['graphql_calls']] == [
        ('client.graphql', 'user')
    ]


def test_grpc_php_namespace_import_binds_duplicate_service_names(tmp_path):
    orders = 'package orders.v1; option php_namespace = "Orders\\\\V1"; service Users { rpc Lookup (Request) returns (Response); }'
    billing = 'package billing.v1; option php_namespace = "Billing\\\\V1"; service Users { rpc Lookup (Request) returns (Response); }'
    endpoints = {'checked': True, 'endpoints':
        extract_proto_rpc_operations(orders, 'orders.proto')
        + extract_proto_rpc_operations(billing, 'billing.proto')}
    (tmp_path / 'client.php').write_text('''<?php
use Grpc\\ChannelCredentials;
use Orders\\V1\\UsersClient as OrdersUsersClient;
$client = new OrdersUsersClient($host, $options);
$client->Lookup($request);
''')
    result = map_grpc_clients(tmp_path, endpoints)
    assert [(call['method'], call['service_hint']) for call in result['grpc_calls']] == [
        ('Lookup', 'orders.v1.Users')]
    assert [(match['service'], match['ambiguous']) for match in result['grpc_matches']] == [
        ('orders.v1.Users', False)]


def test_graphql_import_through_a_parent_directory_disambiguates_duplicate_fragment_names(tmp_path):
    schema = 'type Query { user: User account: Account }'
    endpoints = {'checked': True, 'endpoints': extract_graphql_operations(schema, 'schema.graphql')}
    (tmp_path / 'queries').mkdir()
    (tmp_path / 'fragments').mkdir()
    (tmp_path / 'legacy').mkdir()
    (tmp_path / 'queries' / 'client.graphql').write_text('#import "../fragments/UserFields.graphql"\nquery LoadUser { ...UserFields }\n')
    (tmp_path / 'fragments' / 'UserFields.graphql').write_text('fragment UserFields on Query { user }')
    (tmp_path / 'legacy' / 'UserFields.graphql').write_text('fragment UserFields on Query { account }')

    result = map_graphql_clients(tmp_path, endpoints)

    assert {(call['operation'], call['field']) for call in result['graphql_calls']} == {('QUERY', 'user')}
    assert result['graphql_coverage']['unresolved_imports'] == []


def test_graphql_inline_fragments_are_not_reported_as_on_spreads_or_type_fields(tmp_path):
    schema = 'type Query { user: User } type User { id: ID name: String }'
    endpoints = {'checked': True, 'endpoints': extract_graphql_operations(schema, 'schema.graphql')}
    (tmp_path / 'client.graphql').write_text('''
query LoadUser {
  ... on Query {
    user {
      ... on User { id name }
    }
  }
}
''')
    result = map_graphql_clients(tmp_path, endpoints)
    assert [(call['operation'], call['field']) for call in result['graphql_calls']] == [('QUERY', 'user')]
    assert result['graphql_coverage']['unresolved_imports'] == []
