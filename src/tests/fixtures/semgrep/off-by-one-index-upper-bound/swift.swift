func getValue(_ values: [Int], _ index: Int) -> Int {
    if index <= values.count { // ruleid: off-by-one-index-upper-bound
        return values[index]
    }
    return 0
}
func getSafe(_ values: [Int], _ index: Int) -> Int { if index < values.count { return values[index] }; return 0 }
