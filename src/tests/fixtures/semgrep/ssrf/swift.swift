// ok: ssrf-swift-hint -- constructing a URL alone does not make a network request
URL(string: CommandLine.arguments[1]);
let parsedTarget = URL(string: CommandLine.arguments[1])!
// ruleid-next-line: ssrf-swift-hint
URLSession.shared.dataTask(with: parsedTarget) { _, _, _ in }.resume()
// ok: ssrf-swift-hint
URLSession.shared.dataTask(with: URL(string: "https://api.example.test/status")!) { _, _, _ in }.resume();

// ruleid-next-line: ssrf-swift-hint
URLSession.shared.dataTask(with: URL(string: CommandLine.arguments[1])!) { _, _, _ in }.resume();

let remoteURL = URL(string: CommandLine.arguments[1])!
// ruleid-next-line: ssrf-swift-hint
URLSession.shared.dataTask(with: remoteURL) { _, _, _ in }.resume();

let fixedURL = URL(string: "https://api.example.test/status")!
// ok: ssrf-swift-hint
URLSession.shared.dataTask(with: fixedURL) { _, _, _ in }.resume();
