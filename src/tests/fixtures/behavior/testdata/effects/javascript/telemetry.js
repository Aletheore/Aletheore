const pino = require("pino"); const log = pino();
function f(tree) {
  log.error({ email: 1 }, "failed");  // effect: log error
  tree.error("oak");  // not an effect
}
