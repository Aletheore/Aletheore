package sample

func findUsers(ctx context.Context, request *http.Request, collection *mongo.Collection) {
	collection.Find(ctx, request.URL.Query()) // ruleid: go-nosql-injection
}
