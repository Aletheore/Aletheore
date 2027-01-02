func lookup(_ ldap: LDAP) throws {
    try ldap.search(base: "dc=example,dc=org", filter: "(uid=service-account)") // ok: swift-ldap-injection
}
