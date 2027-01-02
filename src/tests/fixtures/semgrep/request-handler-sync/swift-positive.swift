// ruleid-next-line: request-handler-direct-sync-external-call
func handleRequest(_ request: Request) { client.sendSynchronousRequest(request) }
