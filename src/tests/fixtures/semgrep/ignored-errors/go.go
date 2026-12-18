package sample
func run() {
    _ = doWork() // ruleid: go-ignored-error-result
    if err := doWork(); err != nil { panic(err) }
}
