func handler(_ req: Request) throws -> Bool {
    let value = try req.query.get(String.self, at: "value")
    return try NSRegularExpression(pattern: "(a+)+$").firstMatch(in: value, range: NSRange(value.startIndex..., in: value)) != nil // ruleid: swift-regex-redos-taint-hint
}
