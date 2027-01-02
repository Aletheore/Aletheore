func process(_ values: inout [Int], rows: [Int]) {
    for _ in rows {
        values.sort() // ruleid: swift-sort-inside-loop
    }
    values.sort()
}
