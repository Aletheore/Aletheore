// ruleid-next-line: go-unbounded-recursion
func walk(node *Node) { if node == nil { return }; walk(node.Parent) }
