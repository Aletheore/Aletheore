function lookup(req, client) {
  const filter = `(uid=${req.query.user})`;
  return client.search("ou=people", { filter: filter }, () => {}); // ruleid: javascript-ldap-injection
}
