// ruleid-next-line: header-log-injection-swift-hint
response.setValue(CommandLine.arguments[1], forHTTPHeaderField: "X-Name")
// ok: header-log-injection-swift-hint
response.setValue("safe", forHTTPHeaderField: "X-Name")
