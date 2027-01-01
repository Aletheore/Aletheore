package sample

func cache() {
	cache := make(map[string]string) // ruleid: cache-like-container-may-grow-unbounded
	bounded := NewLRU(128) // ok: cache-like-container-may-grow-unbounded
}
