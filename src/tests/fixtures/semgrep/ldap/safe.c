int ldap_lookup(LDAP *directory, char **argv) {
    return ldap_search(directory, "dc=example,dc=org", LDAP_SCOPE_SUBTREE, "(uid=service)", NULL, 0); // ok: c-ldap-injection
}
