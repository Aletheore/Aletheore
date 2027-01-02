func lookup(_ ldap: LDAP) throws {
    let value = CommandLine.arguments[1]
    try ldap.search(base: "dc=example,dc=org", filter: "(uid=\(value))") // ruleid: swift-ldap-injection
}
