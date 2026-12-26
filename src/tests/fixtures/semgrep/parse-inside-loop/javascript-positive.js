for (const item of items) {
  // ruleid-next-line: javascript-parse-inside-loop
  const row = JSON.parse(payload)
  consume(item, row)
}
