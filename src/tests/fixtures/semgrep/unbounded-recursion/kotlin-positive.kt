// ruleid-next-line: kotlin-unbounded-recursion
fun walk(node: Node?) { if (node == null) return; walk(node.parent) }
