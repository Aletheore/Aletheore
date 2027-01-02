function f() {
  try { g(); } catch (e) {}  // effect: swallowed
  throw new TypeError("x");  // effect: raised TypeError
}
function h() { return new TypeError("x"); }  // not an effect
