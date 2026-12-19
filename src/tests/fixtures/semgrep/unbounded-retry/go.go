package sample
func retry() {
    for retry { // ruleid: unbounded-retry-loop
        client.Request()
    }
    for retry && attempts < maxRetries {
        client.Request()
    }
    // ok: unbounded-retry-loop
    for attempt := 0; attempt < 3; attempt++ {
        client.Request()
    }
}
