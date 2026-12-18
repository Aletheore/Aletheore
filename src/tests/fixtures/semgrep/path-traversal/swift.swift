// ruleid-next-line: path-traversal-swift-hint
FileManager.default.contents(atPath: CommandLine.arguments[1])
// ok: path-traversal-swift-hint
FileManager.default.contents(atPath: "/srv/data/report.txt")
