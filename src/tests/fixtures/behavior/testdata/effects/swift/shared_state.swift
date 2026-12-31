var total = 0
func f(n: Int) {
  total += n  // effect: write total
  var local = 0
  local += n  // not an effect
}
