func load(_ marker: String, _ path: String) throws -> Data {
    if FileManager.default.fileExists(atPath: marker) { // ok: swift-toctou-path-hint
        return try Data(contentsOf: URL(fileURLWithPath: path))
    }
    return try Data(contentsOf: URL(fileURLWithPath: path)) // ok: swift-toctou-path-hint
}
