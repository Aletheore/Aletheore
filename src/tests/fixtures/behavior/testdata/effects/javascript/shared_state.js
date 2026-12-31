const counts = {};
function f(k) {
  counts[k] = 1;  // effect: write counts
  const local = {};
  local[k] = 1;  // not an effect
}
