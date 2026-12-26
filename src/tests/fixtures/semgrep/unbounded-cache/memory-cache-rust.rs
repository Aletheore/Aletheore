use std::collections::HashMap;

fn cache() {
    let mut cache: HashMap<String, String> = HashMap::new(); // ruleid: cache-like-container-may-grow-unbounded
    let bounded = LruCache::new(128); // ok: cache-like-container-may-grow-unbounded
}
