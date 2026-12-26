function lookup(req: Request, client: LdapClient) {
  const filter = `(uid=${escapeFilterValue(req.query.user)})`;
  return client.search("ou=people", { filter: filter }, () => {}); // ok: javascript-ldap-injection
}
