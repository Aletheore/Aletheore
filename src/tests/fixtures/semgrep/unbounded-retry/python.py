while retry:  # ruleid: unbounded-retry-loop
    client.request()
while retry and attempts < MAX_RETRIES:
    client.request()
# ok: unbounded-retry-loop
for attempt in range(3):
    client.request()
