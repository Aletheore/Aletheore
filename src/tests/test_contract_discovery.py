

def test_graphql_directive_arguments_are_not_root_fields():
    from aletheore.api_protocols import extract_graphql_operations
    schema = '''type Query {
  old(id: ID!): String @deprecated(reason: "gone")
  user(id: ID!): User @tag(name: "internal")
  plain: Int
}
'''
    paths = sorted(o["path"] for o in extract_graphql_operations(schema, "schema.graphql"))
    assert paths == ["/Query/old", "/Query/plain", "/Query/user"]
