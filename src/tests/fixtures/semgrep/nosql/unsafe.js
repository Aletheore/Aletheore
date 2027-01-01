function findUsers(req, users) {
  return users.find(req.body); // ruleid: javascript-nosql-injection
}
