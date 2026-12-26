// ruleid-next-line: rust-unbounded-recursion
fn walk(node: Option<Node>) { if node.is_none() { return; } walk(parent(node)); }
