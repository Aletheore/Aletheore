# ruleid-next-line: python-unbounded-recursion
def walk(node):
    if node is None:
        return
    return walk(node.parent)
