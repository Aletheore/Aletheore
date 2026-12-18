package sample
func read(mu *sync.Mutex) {
    mu.Lock()
    defer mu.Unlock()
    // ruleid-next-line: go-lock-held-across-io
    data, _ := os.ReadFile(path)
    _ = data
}
