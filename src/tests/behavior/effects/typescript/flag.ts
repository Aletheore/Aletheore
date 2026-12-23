import { LDClient } from "launchdarkly-node-server-sdk";
export async function f(ld: LDClient, bag: Bag) {
  if (await ld.variation("new-checkout", {}, false)) go();  // effect: check new-checkout
  bag.variation("x");  // not an effect
}
