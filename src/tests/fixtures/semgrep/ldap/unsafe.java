class Sample {
  void find(DirContext context, HttpServletRequest request, SearchControls controls) throws Exception {
    String filter = "(uid=" + request.getParameter("uid") + ")";
    context.search("ou=people", filter, controls); // ruleid: jvm-ldap-injection
  }
}
