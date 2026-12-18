const parsed = JSON.parse(payload)
for (const item of items) { consume(item, parsed) }
