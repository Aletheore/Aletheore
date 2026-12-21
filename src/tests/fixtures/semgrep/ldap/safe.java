class Sample {
  void find(DirContext context, String user, SearchControls controls) throws Exception {
    context.search("ou=people", "(uid={0})", new Object[] {user}, controls); // ok: jvm-ldap-injection
  }
  void findEncoded(DirContext context, HttpServletRequest request, SearchControls controls) throws Exception {
    String uid = LdapEncoder.filterEncode(request.getParameter("uid"));
    context.search("ou=people", "(uid=" + uid + ")", controls); // ok: jvm-ldap-injection
  }
}
