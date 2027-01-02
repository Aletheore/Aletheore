while (retry) { // ruleid: unbounded-retry-loop
  client.request();
}
while (retry && attempts < MAX_RETRIES) { // ruleid: retry-loop-missing-backoff
  client.request();
}
// ok: unbounded-retry-loop
for (let attempt = 0; attempt < 3; attempt++) { // ruleid: retry-loop-missing-backoff
  client.request();
}
for (let retryAttempt = 0; retryAttempt < 3; retryAttempt++) {
  await delay(100);
  client.request();
} // ok: retry-loop-missing-backoff
