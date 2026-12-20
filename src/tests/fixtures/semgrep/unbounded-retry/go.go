package sample
func retry() {
    for retry { // ruleid: unbounded-retry-loop
        client.Request()
    }
    for retry && attempts < maxRetries { // ruleid: retry-loop-missing-backoff
        client.Request()
    }
    // ok: unbounded-retry-loop
    for attempt := 0; attempt < 3; attempt++ { // ruleid: retry-loop-missing-backoff
        client.Request()
    }
}
    for retryAttempt := 0; retryAttempt < 3; retryAttempt++ {
        time.Sleep(time.Second)
        client.Request()
    } // ok: retry-loop-missing-backoff
