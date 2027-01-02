while retry { // ruleid: unbounded-retry-loop
    client.request()
}
while retry && attempts < MAX_RETRIES { // ruleid: retry-loop-missing-backoff
    client.request()
}
// ok: unbounded-retry-loop
for attempt in 0..<3 { // ruleid: retry-loop-missing-backoff
    client.request()
}
for retryAttempt in 0..<3 {
    Thread.sleep(forTimeInterval: 0.1)
    client.request()
} // ok: retry-loop-missing-backoff
