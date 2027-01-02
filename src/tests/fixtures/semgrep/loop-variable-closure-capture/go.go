for _, item := range items { // ruleid: go-loop-variable-closure-capture
    go func() {
        use(item)
    }()
}

for _, item := range items {
    go func(value Item) { use(value) }(item)
}
