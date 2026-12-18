// ruleid-next-line: swift-unbounded-recursion
func walk(_ node: Node?) { guard let node else { return }; walk(node.parent) }
