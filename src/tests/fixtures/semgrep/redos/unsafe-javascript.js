function handler(req) {
  const value = req.query.value;
  return new RegExp("(a+)+$").test(value); // ruleid: javascript-regex-redos-taint-hint
}
