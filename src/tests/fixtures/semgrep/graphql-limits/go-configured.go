srv := graphql.NewServer(schema)
srv.Use(extension.FixedComplexityLimit(100))
