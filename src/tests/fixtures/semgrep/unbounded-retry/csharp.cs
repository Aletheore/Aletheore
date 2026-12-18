class Sample {
  void Retry() {
    while (retry) { // ruleid: unbounded-retry-loop
      client.Request();
    }
    while (retry && attempts < MAX_RETRIES) {
      client.Request();
    }
  }
}
