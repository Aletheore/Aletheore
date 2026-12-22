func readAll(_ request: Request) async throws -> ByteBuffer {
    try await request.body.collect() // ruleid: unbounded-request-stream-read
}

func readBounded(_ request: Request) async throws -> ByteBuffer {
    try await request.body.collect(max: 1024) // ok: unbounded-request-stream-read
}
