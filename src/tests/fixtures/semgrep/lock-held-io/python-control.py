with lock:
    value = cached
requests.get(url)
