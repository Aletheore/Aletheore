# ruleid-next-line: python-unbounded-recursion
def walk(node):
    if node is None:
        return
    return walk(node.parent)


class NodeWalker:
    # ruleid-next-line: python-unbounded-recursion
    def walk(self, node):
        return self.walk(node.parent)


def get_attribute(value):
    return value


class Serializer:
    # ok: python-unbounded-recursion
    def get_attribute(self, instance):
        return get_attribute(instance)

    # ok: python-unbounded-recursion
    def iter_options(self, data):
        return iter_options(data)
