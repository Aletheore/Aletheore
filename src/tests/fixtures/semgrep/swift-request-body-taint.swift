struct SearchRequest {
    let value: String
}

func sqlBody(_ req: Request, db: Database) throws {
    let name = try req.content.decode(String.self)
    let sql = "SELECT * FROM accounts WHERE name = '\(name)'"
    // ruleid-next-line: sql-injection-swift-hint
    db.execute(sql)

    // ok: sql-injection-swift-hint
    db.query("SELECT * FROM accounts WHERE name = ?", [name])
}

func sqlTypedBody(_ req: Request, db: Database) throws {
    let input = try req.content.decode(SearchRequest.self)
    let sql = "SELECT * FROM accounts WHERE name = '\(input.value)'"
    // ruleid-next-line: sql-injection-swift-hint
    db.execute(sql)
    // ok: sql-injection-swift-hint
    db.query("SELECT * FROM accounts WHERE name = ?", [input.value])
}

func sqlVaporQuery(_ req: Request, db: Database) throws {
    let name = try req.query[String.self, at: "name"]
    // ruleid-next-line: sql-injection-swift-hint
    db.execute("SELECT * FROM accounts WHERE name = '\(name)'")
}

func ssrfBody(_ req: Request) throws {
    let target = try req.content.decode(String.self)
    let url = URL(string: target)!
    // ruleid-next-line: ssrf-swift-hint
    URLSession.shared.dataTask(with: url) { _, _, _ in }.resume()

    // ok: ssrf-swift-hint
    URLSession.shared.dataTask(with: URL(string: "https://api.example.test/status")!) { _, _, _ in }.resume()
}

func ssrfTypedBody(_ req: Request) throws {
    let input = try req.content.decode(SearchRequest.self)
    let url = URL(string: input.value)!
    // ruleid-next-line: ssrf-swift-hint
    URLSession.shared.dataTask(with: url) { _, _, _ in }.resume()
    // ok: ssrf-swift-hint
    URLSession.shared.dataTask(with: URL(string: "https://api.example.test/status")!) { _, _, _ in }.resume()
}

func ssrfVaporHeader(_ req: Request) throws {
    let target = req.headers.first(name: "x-target")!
    // ruleid-next-line: ssrf-swift-hint
    URLSession.shared.dataTask(with: URL(string: target)!) { _, _, _ in }.resume()
}

func pathBody(_ req: Request) throws {
    let path = try req.content.decode(String.self)
    // ruleid-next-line: path-traversal-swift-hint
    FileManager.default.contents(atPath: path)

    // ok: path-traversal-swift-hint
    FileManager.default.contents(atPath: "/srv/data/report.txt")
}

func pathTypedBody(_ req: Request) throws {
    let input = try req.content.decode(SearchRequest.self)
    // ruleid-next-line: path-traversal-swift-hint
    FileManager.default.contents(atPath: input.value)
    // ok: path-traversal-swift-hint
    FileManager.default.contents(atPath: "/srv/data/report.txt")
}

func pathVaporParameter(_ req: Request) throws {
    let path = try req.parameters.get("file")!
    // ruleid-next-line: path-traversal-swift-hint
    FileManager.default.contents(atPath: path)
}

func xssBody(_ req: Request) throws -> Response {
    let body = try req.content.decode(String.self)
    return Response(status: .ok, headers: ["Content-Type": "text/html"], body: .init(string: body)) // ruleid: swift-xss-taint
}

func xssTypedBody(_ req: Request) throws -> Response {
    let input = try req.content.decode(SearchRequest.self)
    return Response(status: .ok, headers: ["Content-Type": "text/html"], body: .init(string: input.value)) // ruleid: swift-xss-taint
}

func xssVaporQuery(_ req: Request) throws -> Response {
    let name = try req.query[String.self, at: "name"]
    return Response(status: .ok, headers: ["Content-Type": "text/html"], body: .init(string: name)) // ruleid: swift-xss-taint
}

func xssTypedBodyEscaped(_ req: Request) throws -> Response {
    let input = try req.content.decode(SearchRequest.self)
    let cleaned = try SwiftSoup.clean(input.value, "", Safelist.basic())
    return Response(status: .ok, headers: ["Content-Type": "text/html"], body: .init(string: cleaned)) // ok: swift-xss-taint
}

func xssBodyEscaped(_ req: Request) throws -> Response {
    let body = try req.content.decode(String.self)
    let cleaned = try SwiftSoup.clean(body, "", Safelist.basic())
    return Response(status: .ok, headers: ["Content-Type": "text/html"], body: .init(string: cleaned)) // ok: swift-xss-taint
}
