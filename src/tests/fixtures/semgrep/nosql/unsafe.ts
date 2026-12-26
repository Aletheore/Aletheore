function findUsers(req: Request, users: Collection) {
  return users.find(req.query); // ruleid: javascript-nosql-injection
}
