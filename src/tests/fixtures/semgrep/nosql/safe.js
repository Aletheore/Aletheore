function findActiveUsers(users) {
  return users.find({ active: true }); // ok: javascript-nosql-injection
}
function findText(req) {
  const lines = req.body.split("\n");
  return lines.find(Boolean); // ok: javascript-nosql-injection
}
function findPrBody(pr, users) {
  return users.find(pr.body); // ok: javascript-nosql-injection
}
function findDocumentBody(document, users) {
  return users.find(document.body); // ok: javascript-nosql-injection
}
