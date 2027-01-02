package sample
func read(mu *sync.Mutex) {
    mu.Lock()
    mu.Unlock()
    data, _ := os.ReadFile(path)
    _ = data
}
