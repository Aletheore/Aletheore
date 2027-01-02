def get_client():
    global client
    # ruleid-next-line: python-unsynchronized-lazy-init
    if client is None:
        client = Client()
    return client
