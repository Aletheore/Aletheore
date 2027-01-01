cache = {}
def update(key, value):
    global cache
    with cache_lock:
        # safe: mutation is protected by the lock
        cache[key] = value
