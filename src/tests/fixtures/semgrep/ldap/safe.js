function lookup(req, client) {
  const filter = `(uid=${escapeFilterValue(req.query.user)})`;
  return client.search("ou=people", { filter: filter }, () => {}); // ok: javascript-ldap-injection
}
