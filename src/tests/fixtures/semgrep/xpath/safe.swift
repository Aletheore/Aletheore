import Foundation

func lookup(_ document: XMLDocument) throws {
    try document.nodes(forXPath: "/root/user") // ok: swift-xpath-injection
}
