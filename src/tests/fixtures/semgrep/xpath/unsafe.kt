fun findUser(xpath: XPath, request: HttpServletRequest, document: Document) {
    xpath.evaluate("/users/user[name='" + request.getParameter("name") + "']", document) // ruleid: java-xpath-injection
}
