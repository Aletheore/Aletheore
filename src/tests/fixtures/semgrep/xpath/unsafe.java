class Search {
  Object find(HttpServletRequest request, XPath xpath, Object document) throws Exception {
    String query = "//user[@name='" + request.getParameter("name") + "']";
    return xpath.evaluate(query, document); // ruleid: java-xpath-injection
  }
}
