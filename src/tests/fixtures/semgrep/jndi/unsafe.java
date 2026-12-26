class Lookup {
  Object lookup(HttpServletRequest request, Context context) throws Exception {
    return context.lookup(request.getParameter("name")); // ruleid: java-jndi-injection
  }
}
