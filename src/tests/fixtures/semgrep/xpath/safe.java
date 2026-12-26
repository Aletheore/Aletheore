class Search {
  Object find(XPath xpath, Object document) throws Exception {
    return xpath.evaluate("//user[@active='true']", document); // ok: java-xpath-injection
  }
}
