package sample

func start(ctx context.Context, ch chan<- int, value int) {
    go func() {
        select {
        case <-ctx.Done():
            return
        case ch <- value:
        }
    }()
}
