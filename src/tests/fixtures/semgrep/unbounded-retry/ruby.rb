while retry # ruleid: unbounded-retry-loop
  client.request()
end
while retry && attempts < MAX_RETRIES
  client.request()
end
# ok: unbounded-retry-loop
for attempt in 0...3
  client.request()
end
