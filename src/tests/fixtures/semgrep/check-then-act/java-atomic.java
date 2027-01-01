class Cache {
  void putIfMissing(ConcurrentMap<String, Object> cache, String key, Object value) {
    cache.putIfAbsent(key, value);
  }
}
