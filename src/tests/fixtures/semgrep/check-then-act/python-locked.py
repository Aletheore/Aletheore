with lock:
    if key not in cache:
        cache[key] = make_value()
