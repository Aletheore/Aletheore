function testEvaluatesRequestCode(req) {
  // This is an intentionally vulnerable test example; production rules ignore __tests__.
  // ok: js-eval-express-request
  eval(req.query.code);
}
