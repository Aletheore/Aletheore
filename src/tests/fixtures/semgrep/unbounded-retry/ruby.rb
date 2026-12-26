while retry # ruleid: unbounded-retry-loop
  client.request()
end
while retry && attempts < MAX_RETRIES  # ruleid: retry-loop-missing-backoff
  client.request()
end
# ok: unbounded-retry-loop
for attempt in 0...3  # ruleid: retry-loop-missing-backoff
  client.request()
end
for retry_attempt in 0...3
  sleep(0.1)
  client.request()
end # ok: retry-loop-missing-backoff
