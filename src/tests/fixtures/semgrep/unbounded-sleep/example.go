package main
import "time"
func poll() {
    for { // ruleid: blocking-sleep-in-unbounded-loop-go
        time.Sleep(time.Second)
    }
}
