const server = new ApolloServer({ typeDefs, resolvers, validationRules: [depthLimit(8)] }) // ok: graphql-complexity-limit-not-obvious
