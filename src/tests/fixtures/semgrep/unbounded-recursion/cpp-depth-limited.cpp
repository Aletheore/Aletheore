int walk(Node *node, int depth) { if (node == nullptr || depth >= 10) return 0; return walk(node->parent, depth + 1); }
