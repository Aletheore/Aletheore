func walk(_ node: Node?, depth: Int) { guard let node, depth < 10 else { return }; walk(node.parent, depth + 1) }
