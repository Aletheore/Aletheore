class Cache {
  void putIfMissing(Map<String, Object> cache, String key, Object value) {
    // ruleid-next-line: java-check-then-act-map-update
    if (!cache.containsKey(key)) {
      cache.put(key, value);
    }
  }
}
