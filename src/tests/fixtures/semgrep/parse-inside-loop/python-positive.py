for item in items:
    # ruleid-next-line: python-parse-inside-loop
    row = json.loads(payload)
    consume(item, row)
