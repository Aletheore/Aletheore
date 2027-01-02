def read_config(path):
    handle = open(path)  # ruleid: python-resource-not-closed
    return handle.read()
