object State {
  var total = 0
}
fun f(n: Int) {
  State.total += n  // effect: write State.total
  var local = 0
  local += n  // not an effect
}
