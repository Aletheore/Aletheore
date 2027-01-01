def walk(node, depth=0, max_depth=100):
    if node is None or depth >= max_depth:
        return
    return walk(node.parent, depth + 1, max_depth)
