void walk(Node node, int depth) { if (node == null || depth >= 10) return; walk(node.Parent, depth + 1); }
