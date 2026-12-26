class Sample {
  Object findActiveUsers(MongoCollection collection) {
    return collection.find(Filters.eq("active", true)); // ok: jvm-nosql-injection
  }
}
