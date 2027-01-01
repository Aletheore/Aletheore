// ruleid-next-line: path-traversal-swift-hint
FileManager.default.contents(atPath: CommandLine.arguments[1])
// ok: path-traversal-swift-hint
FileManager.default.contents(atPath: "/srv/data/report.txt")

func checkedFile(root: String, candidate: String) -> Data? {
    let rootPath = URL(fileURLWithPath: root).resolvingSymlinksInPath().standardizedFileURL.path
    let candidatePath = URL(fileURLWithPath: candidate).resolvingSymlinksInPath().standardizedFileURL.path
    if candidatePath.hasPrefix(rootPath + "/") {
        // ok: path-traversal-swift-hint
        return FileManager.default.contents(atPath: candidatePath)
    }
    return nil
}
