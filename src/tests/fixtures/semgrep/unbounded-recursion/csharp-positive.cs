// ruleid-next-line: csharp-unbounded-recursion
void walk(Node node) { if (node == null) return; walk(node.Parent); }
