cache = {}
def update(key, value):
    global cache
    # ruleid-next-line: python-shared-global-mutation
    cache[key] = value

events = []
def append_event(value):
    global events
    # ruleid-next-line: python-shared-global-mutation
    events.append(value)
