while retry:  # ruleid: unbounded-retry-loop
    client.request()
while retry and attempts < MAX_RETRIES:
    client.request()
