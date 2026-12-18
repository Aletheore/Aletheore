// ruleid-next-line: c-unbounded-recursion
int walk(Node *node) { if (node == NULL) return 0; return walk(node->parent); }
