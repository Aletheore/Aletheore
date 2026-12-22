function handler(req) {
  const value = req.query.value;
  new RegExp("(a+)+$").test(value); // ruleid: javascript-regex-redos-taint-hint
  return new RegExp("((a|b)+)+$").test(value); // ruleid: javascript-regex-redos-taint-hint
}
