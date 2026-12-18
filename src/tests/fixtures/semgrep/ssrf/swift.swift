// ruleid-next-line: ssrf-swift-hint
URL(string: CommandLine.arguments[1]);
// ok: ssrf-swift-hint
URL(string: "https://api.example.test/status");
