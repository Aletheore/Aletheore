schema = strawberry.Schema(query=Query, extensions=[QueryDepthLimiter(max_depth=8)])  # ok: graphql-complexity-limit-not-obvious
