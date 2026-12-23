let total = 0;
export function f(n: number) {
  total += n;  // effect: write total
  let mine = 0;
  mine += n;  // not an effect
}
