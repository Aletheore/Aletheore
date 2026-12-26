fn lookup(ldap: &mut ldap3::LdapConn) {
    ldap.search("dc=example,dc=org", ldap3::Scope::Subtree, "(uid=service-account)", ["uid"]); // ok: rust-ldap-injection
}
