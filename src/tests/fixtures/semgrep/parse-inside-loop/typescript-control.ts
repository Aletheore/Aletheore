const parsed: unknown = JSON.parse(payload)
for (const item of items) { consume(item, parsed) }
