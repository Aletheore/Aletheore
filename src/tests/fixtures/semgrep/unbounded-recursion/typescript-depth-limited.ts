function walk(node: Node | null, depth: number): void { if (!node || depth >= 10) return; walk(node.parent, depth + 1) }
