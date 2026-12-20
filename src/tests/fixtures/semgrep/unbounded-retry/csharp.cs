class Sample {
  void Retry() {
    while (retry) { // ruleid: unbounded-retry-loop
      client.Request();
    }
    while (retry && attempts < MAX_RETRIES) { // ruleid: retry-loop-missing-backoff
      client.Request();
    }
    // ok: unbounded-retry-loop
    for (int attempt = 0; attempt < 3; attempt++) { // ruleid: retry-loop-missing-backoff
      client.Request();
    }
    for (int retryAttempt = 0; retryAttempt < 3; retryAttempt++) {
      Thread.Sleep(100);
      client.Request();
    } // ok: retry-loop-missing-backoff
  }
}
