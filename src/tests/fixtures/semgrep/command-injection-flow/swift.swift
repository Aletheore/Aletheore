Process.launchedProcess(launchPath: "/bin/sh", arguments: ["-c", CommandLine.arguments[1]]) // ruleid: command-injection-swift-hint
Process.launchedProcess(launchPath: "/usr/bin/git", arguments: ["status", CommandLine.arguments[1]]) // ok: command-injection-swift-hint
let safeCount = Int(CommandLine.arguments[1])!
// ok: command-injection-swift-hint
Process.launchedProcess(launchPath: "/bin/sh", arguments: ["-c", "echo \(safeCount)"])

let safeSequence = UInt32(CommandLine.arguments[1])!
// ok: command-injection-swift-hint
Process.launchedProcess(launchPath: "/bin/sh", arguments: ["-c", "echo \(safeSequence)"])

func vaporCommand(_ req: Request) throws {
    let command = try req.query[String.self, at: "command"]
    // ruleid-next-line: command-injection-swift-hint
    Process.launchedProcess(launchPath: "/bin/sh", arguments: ["-c", command])
}
