// ruleid-next-line: request-handler-direct-sync-external-call
fun handleRequest(request: Request) { client.execute(request); }
