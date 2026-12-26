parsed = json.loads(payload)
for item in items:
    consume(item, parsed)
