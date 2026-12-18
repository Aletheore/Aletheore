fun findActiveUsers(collection: MongoCollection<*>) =
    collection.find(Filters.eq("active", true))
