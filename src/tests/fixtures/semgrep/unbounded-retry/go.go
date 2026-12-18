package sample
func retry() {
    for retry { // ruleid: unbounded-retry-loop
        client.Request()
    }
    for retry && attempts < maxRetries {
        client.Request()
    }
}
