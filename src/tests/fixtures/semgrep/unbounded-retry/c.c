void retry(void) {
  while (retry) { /* ruleid: unbounded-retry-loop */
    client.request();
  }
  while (retry && attempts < MAX_RETRIES) { // ruleid: retry-loop-missing-backoff
    client.request();
  }
  // ok: unbounded-retry-loop
  for (int attempt = 0; attempt < 3; attempt++) { // ruleid: retry-loop-missing-backoff
    client.request();
  }
}
  for (int retryAttempt = 0; retryAttempt < 3; retryAttempt++) {
    sleep(1);
    client.request();
  } // ok: retry-loop-missing-backoff
