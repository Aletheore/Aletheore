int walk(Node *node, int depth) { if (node == NULL || depth >= 10) return 0; return walk(node->parent, depth + 1); }
