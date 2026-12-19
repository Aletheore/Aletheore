fn retry() {
    while retry { // ruleid: unbounded-retry-loop
        client.request();
    }
    while retry && attempts < MAX_RETRIES {
        client.request();
    }
    // ok: unbounded-retry-loop
    for attempt in 0..3 {
        client.request();
    }
}
