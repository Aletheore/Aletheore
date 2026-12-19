package sample
// ruleid-next-line: go-shared-global-mutation-in-goroutine
var cache = map[string]int{}
func update(key string, value int) {
    go func() {
        cache[key] = value
    }()
}
