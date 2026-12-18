fun lookup(request: HttpServletRequest, context: Context) {
    context.lookup(request.getParameter("name")) // ruleid: java-jndi-injection
}
