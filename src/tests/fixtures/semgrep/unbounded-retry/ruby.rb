while retry # ruleid: unbounded-retry-loop
  client.request()
end
while retry && attempts < MAX_RETRIES
  client.request()
end
