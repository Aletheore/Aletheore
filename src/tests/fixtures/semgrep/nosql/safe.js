function findActiveUsers(users) {
  return users.find({ active: true }); // ok: javascript-nosql-injection
}
