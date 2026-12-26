fn run(items: &mut Vec<String>) {
    loop {
        items.push(read_next()); // ruleid: rust-unbounded-collection-growth
    }
}
fn bounded(items: &mut Vec<String>, limit: usize) {
    for _ in 0..limit { items.push(read_next()); }
}
