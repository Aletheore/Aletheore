// ruleid-next-line: path-traversal-rust-hint
std::fs::read(std::env::args().nth(1).unwrap());
// ok: path-traversal-rust-hint
std::fs::read("/srv/data/report.txt");

fn checked_path(root: std::path::PathBuf, candidate: std::path::PathBuf) -> std::io::Result<Vec<u8>> {
    let root_canon = root.canonicalize()?;
    let candidate_canon = candidate.canonicalize()?;
    if candidate_canon.starts_with(&root_canon) {
        // ok: path-traversal-rust-hint
        std::fs::read(candidate_canon)
    } else {
        Err(std::io::Error::new(std::io::ErrorKind::PermissionDenied, "outside root"))
    }
}
