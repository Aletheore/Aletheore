fun walk(node: Node?, depth: Int) { if (node == null || depth >= 10) return; walk(node.parent, depth + 1) }
