for _, item := range items { // ruleid: go-unbounded-concurrent-fanout
    go processItem(item)
}

for item := range jobs {
    processItem(item)
}

var group errgroup.Group
for _, item := range items {
    item := item
    group.Go(func() error { return processItem(item) }) // ruleid: go-unbounded-concurrent-fanout
}
