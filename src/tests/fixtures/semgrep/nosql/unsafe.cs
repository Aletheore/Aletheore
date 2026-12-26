class Sample {
  object Find(HttpRequest request, IMongoCollection<BsonDocument> collection) {
    return collection.Find(BsonDocument.Parse(request.Query["filter"])); // ruleid: csharp-nosql-injection
  }
}
