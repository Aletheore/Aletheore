fun getValue(values: IntArray, index: Int): Int {
    if (index <= values.size) { // ruleid: off-by-one-index-upper-bound
        return values[index]
    }
    return 0
}
fun getSafe(values: IntArray, index: Int): Int = if (index < values.size) values[index] else 0
