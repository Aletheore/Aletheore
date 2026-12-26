def get_client():
    global client
    with init_lock:
        if client is None:
            client = Client()
    return client

def get_local_value():
    local_value = None
    if local_value is None:  # ok: this value is local to each call
        local_value = create_value()
    return local_value
