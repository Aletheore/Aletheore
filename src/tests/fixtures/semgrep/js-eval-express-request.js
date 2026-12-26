const vm = require("vm");
const nodeVm = require("node:vm");
const { runInNewContext } = require("vm");
const { runInNewContext: evalInSandbox, isContext } = require("node:vm");

function unsafeEvalVariants(req) {
  // ruleid: js-eval-express-request
  eval(req.query.expr);
  const { code } = req.body;
  // ruleid: js-eval-express-request
  eval("1 + " + code);
  // ruleid: js-eval-express-request
  globalThis.eval(`(${req.params.expr})`);
}

function unsafeHeaderGetterEval(req) {
  // ruleid: js-eval-express-request
  eval(req.get("x-code"));
  // ruleid: js-eval-express-request
  new Function(req.header("x-code"));
}

function unsafeNamedRequestHeaderGetterEval(request) {
  // ruleid: js-eval-express-request
  eval(request.get("x-code"));
  // ruleid: js-eval-express-request
  new Function(request.header("x-code"));
}

function unsafeFunctionVariants(req) {
  // ruleid: js-eval-express-request
  const fn = new Function(req.body.fn);
  // ruleid: js-eval-express-request
  const twoArgs = new Function(req.query.arg, req.body.body);
  // ruleid: js-eval-express-request
  const callWithoutNew = Function("x", "return " + req.headers["x-op"]);
  return [fn, twoArgs, callWithoutNew];
}

function unsafeVmVariants(req) {
  // ruleid: js-eval-express-request
  vm.runInNewContext(req.query.script);
  // ruleid: js-eval-express-request
  nodeVm.runInNewContext(req.body.script, { safe: true });
  // ruleid: js-eval-express-request
  runInNewContext("result = " + req.params.val);
  // ruleid: js-eval-express-request
  evalInSandbox(`(${req.headers["x-code"]})`);
}

function unsafeSetTimeoutStrings(req) {
  // ruleid: js-eval-express-request
  setTimeout(req.query.callback, 100);
  // ruleid: js-eval-express-request
  setTimeout("console.log(" + req.body.msg + ")", 50);
  // ruleid: js-eval-express-request
  setTimeout(`handle(${req.params.id})`, 10);
  const delayed = String(req.headers["x-run"]);
  // ruleid: js-eval-express-request
  globalThis.setTimeout(delayed, 20);
}

function handleRequest(value) {
  return value;
}

function safeSetTimeoutFunctionReferences(req) {
  // ok: js-eval-express-request
  setTimeout(() => handleRequest(req.query.id), 100);
  // ok: js-eval-express-request
  setTimeout(function () {
    return req.body.name;
  }, 100);
  const arrowRef = () => handleRequest(req.params.id);
  // ok: js-eval-express-request
  setTimeout(arrowRef, 100);
  function declaredFn() {
    return req.headers["x-id"];
  }
  // ok: js-eval-express-request
  setTimeout(declaredFn, 100);
  // ok: js-eval-express-request
  setTimeout(handleRequest, 100, req.query.id);
  // ok: js-eval-express-request
  setTimeout(handleRequest.bind(null, req.body.id), 100);
  // ok: js-eval-express-request
  globalThis.setTimeout(handleRequest.bind(null, req.query.id), 100);
  // ok: js-eval-express-request
  setTimeout(handleRequest, req.query.delay);
  // ok: js-eval-express-request
  setTimeout(handleRequest, parseInt(req.query.delay, 10));
  // ok: js-eval-express-request
  setTimeout("console.log('ready')", 100);
}

function safeConstantsSanitizersAndOtherReceivers(req) {
  // ok: js-eval-express-request
  eval("2 + 2");
  // ok: js-eval-express-request
  eval("count = " + Number(req.query.count));
  // ok: js-eval-express-request
  new Function("a", "return a + 1");
  // ok: js-eval-express-request
  vm.runInNewContext("input + 1", { input: req.body.val });
  // ok: js-eval-express-request
  isContext(req.body);
  const db = openDatabase();
  // ok: js-eval-express-request
  db.eval(req.query.expr);
  // ok: js-eval-express-request
  db.runInNewContext(req.query.script);
}
