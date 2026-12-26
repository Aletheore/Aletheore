function walk(node, depth = 0, maxDepth = 10) { if (!node || depth >= maxDepth) return; return walk(node.parent, depth + 1, maxDepth) }
