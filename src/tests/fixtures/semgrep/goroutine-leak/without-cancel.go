package sample

func start(ch chan<- int, value int) {
    // ruleid-next-line: go-goroutine-without-cancellation
    go func() {
        ch <- value
    }()
}
