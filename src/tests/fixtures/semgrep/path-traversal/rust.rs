// ruleid-next-line: path-traversal-rust-hint
std::fs::read(std::env::args().nth(1).unwrap());
// ok: path-traversal-rust-hint
std::fs::read("/srv/data/report.txt");
