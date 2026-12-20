def split_name(name):
    if "." in name:
        return split_name(name.rpartition(".")[0])  # ok: python-unbounded-recursion
    return [name]
