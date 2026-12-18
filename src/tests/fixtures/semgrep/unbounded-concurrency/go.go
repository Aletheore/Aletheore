for _, item := range items { // ruleid: go-unbounded-concurrent-fanout
    go processItem(item)
}

for item := range jobs {
    processItem(item)
}
