fun run(items: MutableList<String>) {
    while (true) {
        items.add(readNext()) // ruleid: kotlin-unbounded-collection-growth
    }
}
