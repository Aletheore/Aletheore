package sample

func findActiveUsers(ctx context.Context, collection *mongo.Collection) {
	collection.Find(ctx, bson.M{"active": true}) // ok: go-nosql-injection
}
