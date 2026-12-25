class Handler {
  void handle(HttpServletRequest request) {
    String value = request.getParameter("value");
    Pattern.matches("(a+)+$", value); // ruleid: java-regex-redos-taint-hint
    Pattern.matches("((a|b)+)+$", value); // ruleid: java-regex-redos-taint-hint
  }
}
