def append_item(item, values=[]):  # ruleid: python-mutable-default
    values.append(item)
    return values


def append_item_safely(item, values=None):  # ok: python-mutable-default
    if values is None:
        values = []
    values.append(item)
    return values


def accepts_mapping(options={}):  # ruleid: python-mutable-default
    return options


def accepts_set(values=set()):  # ruleid: python-mutable-default
    return values


def accepts_list(values=list()):  # ruleid: python-mutable-default
    return values


def accepts_immutable(enabled=False):  # ok: python-mutable-default
    return enabled
