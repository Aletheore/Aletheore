fun find(context: DirContext, user: String, controls: SearchControls) {
    context.search("ou=people", "(uid={0})", arrayOf(user), controls) // ok: jvm-ldap-injection
}
