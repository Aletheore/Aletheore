func run(_ items: inout [String]) {
    while true {
        items.append(readNext()) // ruleid: swift-unbounded-collection-growth
    }
}
