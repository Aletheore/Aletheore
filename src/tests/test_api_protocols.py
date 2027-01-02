

def test_tokenizer_is_linear_on_unterminated_block_comments():
    import time
    from aletheore.api_protocols import _tokens

    start = time.monotonic()
    _tokens("/* a\n" * 60_000)
    assert time.monotonic() - start < 5


def test_graphql_field_named_schema_does_not_clear_default_roots():
    from aletheore.api_protocols import extract_graphql_operations

    gql = """
    type Query {
      schema: String
      health: String
    }
    type User {
      id: ID!
    }
    """
    ops = extract_graphql_operations(gql, "schema.graphql")
    assert [op["path"] for op in ops] == ["/Query/schema", "/Query/health"]
