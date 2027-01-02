func handleRequest(_ request: Request) { client.timeoutIntervalForRequest = 5; client.sendSynchronousRequest(request) }
