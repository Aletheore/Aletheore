void retry(void) {
  while (retry) { /* ruleid: unbounded-retry-loop */
    client.request();
  }
  while (retry && attempts < MAX_RETRIES) {
    client.request();
  }
  // ok: unbounded-retry-loop
  for (int attempt = 0; attempt < 3; attempt++) {
    client.request();
  }
}
