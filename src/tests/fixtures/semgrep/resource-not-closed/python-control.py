def read_config(path):
    with open(path) as handle:
        return handle.read()


def read_config_and_close(path):
    handle = open(path)
    try:
        return handle.read()
    finally:
        handle.close()
