package sample

func run(wg *sync.WaitGroup) {
    // ruleid-next-line: go-waitgroup-add-after-go
    go func() { defer wg.Done() }()
    wg.Add(1)
}
