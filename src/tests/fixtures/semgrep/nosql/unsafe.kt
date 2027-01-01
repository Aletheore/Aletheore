fun findUsers(request: HttpServletRequest, collection: MongoCollection<*>) =
    collection.find(Document.parse(request.getParameter("filter"))) // ruleid: jvm-nosql-injection
