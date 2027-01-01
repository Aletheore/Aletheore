func walk(node *Node, depth int) { if node == nil || depth >= 10 { return }; walk(node.Parent, depth+1) }
