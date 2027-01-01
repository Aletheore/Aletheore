if marker.exists() { // ok: rust-toctou-path-hint
    return std::fs::read(path);
}
return std::fs::read(path); // ok: rust-toctou-path-hint
