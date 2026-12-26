func render(_ req: Request) throws -> Response {
    let name = try SwiftSoup.clean(req.query.get(String.self, at: "name"), "", Safelist.basic())
    return Response(status: .ok, headers: ["Content-Type": "text/html"], body: .init(string: name)) // ok: swift-xss-taint
}
