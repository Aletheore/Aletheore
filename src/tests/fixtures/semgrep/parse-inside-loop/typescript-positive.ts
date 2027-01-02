for (const item of items) {
  // ruleid-next-line: javascript-parse-inside-loop
  const row: unknown = JSON.parse(payload)
  consume(item, row)
}
