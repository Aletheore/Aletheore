// ruleid-next-line: javascript-unbounded-recursion
function walk(node) { if (!node) return; return walk(node.parent) }
