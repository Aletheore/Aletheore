while retry:  # ruleid: unbounded-retry-loop
    client.request()
while retry and attempts < MAX_RETRIES:  # ruleid: retry-loop-missing-backoff
    client.request()
while retry and retry_count < 3:  # ruleid: retry-loop-missing-backoff
    client.request()
while retry_count <= 3 and retry:  # ruleid: retry-loop-missing-backoff
    client.request()
while retry and retry_count < 3:  # ok: unbounded-retry-loop
    time.sleep(0.1)
    client.request()  # ok: retry-loop-missing-backoff
# ok: unbounded-retry-loop
for attempt in range(3):  # ruleid: retry-loop-missing-backoff
    client.request()
for retry_attempt in range(3):
    time.sleep(0.1)
    client.request()  # ok: retry-loop-missing-backoff
