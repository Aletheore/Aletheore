fn retry() {
    while retry { // ruleid: unbounded-retry-loop
        client.request();
    }
    while retry && attempts < MAX_RETRIES { // ruleid: retry-loop-missing-backoff
        client.request();
    }
    // ok: unbounded-retry-loop
    for attempt in 0..3 { // ruleid: retry-loop-missing-backoff
        client.request();
    }
}
    for retry_attempt in 0..3 {
        std::thread::sleep(Duration::from_millis(100));
        client.request();
    } // ok: retry-loop-missing-backoff
