// ruleid: go-shared-global-mutation-in-goroutine
package sample
var cache = map[string]int{}
func update(key string, value int) {
    go func() {
        cache[key] = value
    }()
}
