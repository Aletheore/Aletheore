class RequestBodyReader {
    suspend fun readAll(call: ApplicationCall): String {
        return call.receiveText() // ruleid: unbounded-request-stream-read
    }

    suspend fun readStructured(call: ApplicationCall): Payload {
        return call.receive<Payload>() // ok: unbounded-request-stream-read
    }
}
