function handler(req: { query: { value: string } }) {
  const value = req.query.value;
  return new RegExp("^[a-z0-9]+$").test(value); // ok: javascript-regex-redos-taint-hint
}
