package main

func findRoot(node *Node) {
	for node != nil { // ruleid: go-uncapped-parent-walk
		node = node.Parent
	}
}

func findRootBounded(node *Node, hops int) {
	for node != nil && hops < 128 {
		node = node.Parent
		hops++
	}
}
