fun process(values: MutableList<Int>, rows: List<Int>) {
    for (row in rows) {
        values.sort() // ruleid: kotlin-sort-inside-loop
    }
    values.sort()
}
