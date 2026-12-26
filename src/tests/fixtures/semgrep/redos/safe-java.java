class Handler {
  void handle(HttpServletRequest request) {
    String value = request.getParameter("value");
    Pattern.compile("^[a-z0-9]+$").matcher(value).matches(); // ok: java-regex-redos-taint-hint
  }
}
