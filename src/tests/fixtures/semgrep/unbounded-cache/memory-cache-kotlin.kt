fun cache() {
    val cache = mutableMapOf<String, String>() // ruleid: cache-like-container-may-grow-unbounded
    val bounded = LruCache<String, String>(128) // ok: cache-like-container-may-grow-unbounded
}
