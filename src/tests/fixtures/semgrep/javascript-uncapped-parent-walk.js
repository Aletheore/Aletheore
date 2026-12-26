function findRoot(node) {
  while (node !== null) { // ruleid: javascript-uncapped-parent-walk
    node = node.parent;
  }
}

function findRootBounded(node, hops) {
  while (node !== null && hops < 128) {
    node = node.parent;
    hops += 1;
  }
}
