int ldap_lookup(LDAP *directory, char **argv) {
    return ldap_search(directory, "dc=example,dc=org", LDAP_SCOPE_SUBTREE, argv[1], nullptr, 0); // ruleid: cpp-ldap-injection
}
