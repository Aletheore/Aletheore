package sample
func run(items []string) {
    for {
        items = append(items, readNext()) // ruleid: go-unbounded-collection-growth
    }
}
