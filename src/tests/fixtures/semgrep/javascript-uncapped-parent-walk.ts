type Node = { parent: Node | null };
function findRoot(node: Node | null): Node | null {
  while (node !== null) { // ruleid: javascript-uncapped-parent-walk
    node = node.parent;
  }
  return node;
}
function findRootBounded(node: Node | null, hops: number): Node | null {
  while (node !== null && hops < 128) { node = node.parent; hops += 1; }
  return node;
}
