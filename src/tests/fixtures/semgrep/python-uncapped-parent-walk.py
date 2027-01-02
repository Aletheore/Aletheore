def find_root(node):
    while node is not None:  # ruleid: python-uncapped-parent-walk
        node = node.parent
    return None


def find_root_bounded(node):
    hops = 0
    while node is not None and hops < 128:  # ok: python-uncapped-parent-walk
        node = node.parent
        hops += 1
    return None
