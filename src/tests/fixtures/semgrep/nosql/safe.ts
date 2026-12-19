function findActiveUsers(users: Collection) {
  return users.find({ active: true }); // ok: javascript-nosql-injection
}
