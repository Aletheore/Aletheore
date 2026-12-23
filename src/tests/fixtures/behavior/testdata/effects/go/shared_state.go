package a

var total int
func f(n int) {
	total += n  // effect: write total
	local := 0
	local += n  // not an effect
}
