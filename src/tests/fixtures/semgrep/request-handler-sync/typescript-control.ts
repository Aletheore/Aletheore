function handleRequest(request: Request) { fetch(url, { signal: AbortSignal.timeout(5000) }); }
