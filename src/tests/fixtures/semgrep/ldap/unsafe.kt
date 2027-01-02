fun find(context: DirContext, request: HttpServletRequest, controls: SearchControls) {
    val filter = "(uid=" + request.getParameter("uid") + ")"
    context.search("ou=people", filter, controls) // ruleid: jvm-ldap-injection
}
