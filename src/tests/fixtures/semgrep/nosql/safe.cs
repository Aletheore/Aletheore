class Sample {
  object Find(IMongoCollection<BsonDocument> collection) {
    var filter = Builders<BsonDocument>.Filter.Eq("active", true);
    return collection.Find(filter); // ok: csharp-nosql-injection
  }
}
