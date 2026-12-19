if os.path.exists(path):
    with open(path, "rb") as stream:  # ruleid: python-check-then-use-race
        consume(stream.read())

fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)  # ok: python-check-then-use-race
