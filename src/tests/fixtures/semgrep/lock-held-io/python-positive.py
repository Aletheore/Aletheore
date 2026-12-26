with lock:
    # ruleid-next-line: python-lock-held-across-io
    requests.get(url)
