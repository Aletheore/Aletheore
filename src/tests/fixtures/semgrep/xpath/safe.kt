fun findUser(xpath: XPath, document: Document, name: String) {
    xpath.evaluate("/users/user[name=$name]", document)
}
