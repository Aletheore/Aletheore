if path.exists() {
    return std::fs::read(path); // ruleid: rust-toctou-path-hint
}
