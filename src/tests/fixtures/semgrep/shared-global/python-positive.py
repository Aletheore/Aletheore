cache = {}
def update(key, value):
    global cache
    # ruleid-next-line: python-shared-global-mutation
    cache[key] = value
