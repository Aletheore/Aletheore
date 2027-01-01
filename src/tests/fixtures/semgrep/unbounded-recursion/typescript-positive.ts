// ruleid-next-line: javascript-unbounded-recursion
function walk(node: Node | null): void { if (!node) return; walk(node.parent) }
