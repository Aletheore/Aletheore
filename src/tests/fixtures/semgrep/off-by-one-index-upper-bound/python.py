def get_value(values, index):
    if index <= len(values):  # ruleid: off-by-one-index-upper-bound
        return values[index]
    return None

def get_safe(values, index):
    if index < len(values):
        return values[index]
