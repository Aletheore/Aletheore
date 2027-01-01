package sample

import "sync"

func run(wg *sync.WaitGroup) {
    wg.Add(1)
    go func() {
        defer wg.Done()
        work()
    }()
}
