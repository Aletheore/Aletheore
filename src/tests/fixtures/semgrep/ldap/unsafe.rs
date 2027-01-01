fn lookup(ldap: &mut ldap3::LdapConn) {
    let filter = std::env::var("LDAP_FILTER").unwrap_or_default();
    ldap.search("dc=example,dc=org", ldap3::Scope::Subtree, &filter, ["uid"]); // ruleid: rust-ldap-injection
}
