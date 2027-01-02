var cache: [String: String] = [:] // ruleid: cache-like-container-may-grow-unbounded
let bounded = LRUCache<String, String>(capacity: 128) // ok: cache-like-container-may-grow-unbounded
