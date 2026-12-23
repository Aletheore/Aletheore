export function f() {
  try { g(); } catch (e) { throw new ApiError("x"); }  // effect: translated ApiError
  throw new RangeError("x");  // effect: raised RangeError
}
export function h() { return new RangeError("x"); }  // not an effect
