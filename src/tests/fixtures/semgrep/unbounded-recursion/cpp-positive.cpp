// ruleid-next-line: cpp-unbounded-recursion
int walk(Node *node) { if (node == nullptr) return 0; return walk(node->parent); }
