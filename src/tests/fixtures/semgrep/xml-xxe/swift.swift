import Foundation

func parseUntrusted(_ data: Data, allowEntities: Bool) {
    let parser = XMLParser(data: data)
    parser.shouldResolveExternalEntities = true // ruleid: swift-xml-external-entities-enabled
    let safeParser = XMLParser(data: data)
    safeParser.shouldResolveExternalEntities = false // ok: swift-xml-external-entities-enabled
}
