func lookup(_ document: XMLDocument) throws {
    let query = CommandLine.arguments[1]
    try document.nodes(forXPath: query) // ruleid: swift-xpath-injection
}
