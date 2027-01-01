func getValue(values []int, index int) int {
    if index <= len(values) { // ruleid: off-by-one-index-upper-bound
        return values[index]
    }
    return 0
}
func getSafe(values []int, index int) int { if index < len(values) { return values[index] }; return 0 }
