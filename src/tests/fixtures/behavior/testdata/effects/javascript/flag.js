const { initialize } = require("unleash-client"); const unleash = initialize({});
function f(bag) {
  if (unleash.isEnabled("new-checkout")) go();  // effect: check new-checkout
  bag.isEnabled("x");  // not an effect
}
