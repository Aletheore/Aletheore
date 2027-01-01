package sample
var cache = map[string]int{}
var mu sync.Mutex
func update(key string, value int) {
    go func() {
        mu.Lock()
        cache[key] = value
        mu.Unlock()
    }()
}
