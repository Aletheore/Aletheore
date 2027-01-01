import pLimit from "p-limit";
const limit = pLimit(4);  // effect: pool 4
export async function f(xs: X[]) {
  await Promise.all(xs.map((x) => limit(() => g(x))));  // effect: spawn g
  xs.map((x) => h(x));  // not an effect
}
