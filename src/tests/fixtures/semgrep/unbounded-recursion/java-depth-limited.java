void walk(Node node, int depth) { if (node == null || depth >= 10) return; walk(node.parent, depth + 1); }
