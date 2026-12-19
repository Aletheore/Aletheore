class Sample {
  void find(DirContext context, String user, SearchControls controls) throws Exception {
    context.search("ou=people", "(uid={0})", new Object[] {user}, controls); // ok: jvm-ldap-injection
  }
}
