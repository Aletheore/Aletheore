srv := graphql.NewServer(schema)
srv.Use(extension.FixedComplexityLimit(100)) // ok: graphql-complexity-limit-not-obvious
