fn walk(node: Option<Node>, depth: usize) { if node.is_none() || depth >= 10 { return; } walk(parent(node), depth + 1); }
