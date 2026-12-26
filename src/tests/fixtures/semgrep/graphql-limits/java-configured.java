GraphQL graphQL = GraphQL.newGraphQL(schema).instrumentation(new MaxQueryDepthInstrumentation(8)).build(); // ok: graphql-complexity-limit-not-obvious
