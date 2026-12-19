class Sample {
  void Retry() {
    while (retry) { // ruleid: unbounded-retry-loop
      client.Request();
    }
    while (retry && attempts < MAX_RETRIES) {
      client.Request();
    }
    // ok: unbounded-retry-loop
    for (int attempt = 0; attempt < 3; attempt++) {
      client.Request();
    }
  }
}
