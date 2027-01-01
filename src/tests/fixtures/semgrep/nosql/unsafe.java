class Sample {
  Object findUsers(HttpServletRequest request, MongoCollection collection) {
    return collection.find(Document.parse(request.getParameter("filter"))); // ruleid: jvm-nosql-injection
  }
}
