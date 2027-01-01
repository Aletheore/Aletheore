func render(_ req: Request) throws -> Response {
    let name = try req.query.get(String.self, at: "name")
    return Response(status: .ok, headers: ["Content-Type": "text/html"], body: .init(string: name)) // ruleid: swift-xss-taint
}
