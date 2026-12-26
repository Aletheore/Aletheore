// ruleid-next-line: java-unbounded-recursion
void walk(Node node) { if (node == null) return; walk(node.parent); }
