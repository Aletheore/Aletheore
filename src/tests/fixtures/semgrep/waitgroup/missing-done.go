// ruleid: go-waitgroup-goroutine-without-done
package sample

import "sync"

func run(wg *sync.WaitGroup) {
    wg.Add(1)
    go func() {
        work()
    }()
}
