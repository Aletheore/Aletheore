class Cache {
  void putIfMissing(Map<String, Object> cache, String key, Object value) {
    // ruleid-next-line: java-check-then-act-map-update
    if (!cache.containsKey(key)) {
      cache.put(key, value);
    }
  }

  void collectLocally(List<Route> routes) {
    Map<String, Route> acceptedTypes = new HashMap<>();
    for (Route route : routes) {
      // ok: java-check-then-act-map-update
      if (!acceptedTypes.containsKey(route.type())) {
        acceptedTypes.put(route.type(), route);
      }
    }
  }
}
