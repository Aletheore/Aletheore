def load_repository_file(path):
    payload = path.read_text()  # ruleid: python-repository-file-read-without-visible-size-cap
    return payload

def load_csv(path):
    return pd.read_csv(path)  # ruleid: python-repository-file-read-without-visible-size-cap

def map_input(file_obj, size):
    return mmap.mmap(file_obj.fileno(), 0)  # ruleid: python-repository-file-read-without-visible-size-cap
