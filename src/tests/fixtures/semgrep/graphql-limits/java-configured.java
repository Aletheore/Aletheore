GraphQL graphQL = GraphQL.newGraphQL(schema).instrumentation(new MaxQueryDepthInstrumentation(8)).build();
