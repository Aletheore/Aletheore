fn retry() {
    while retry { // ruleid: unbounded-retry-loop
        client.request();
    }
    while retry && attempts < MAX_RETRIES {
        client.request();
    }
}
