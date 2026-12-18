def load_repository_file(path):
    payload = path.read_text()  # ruleid: python-repository-file-read-without-visible-size-cap
    return payload
