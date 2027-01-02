package sample

var cache = map[string]int{}

func update(key string, value int) {
	// ok: go-shared-global-mutation-in-goroutine
	cache[key] = value
}

func startUnrelatedWork() {
	go func() {
		writeLog("started")
	}()
}
