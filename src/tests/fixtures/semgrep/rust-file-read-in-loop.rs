fn process_all(matches: Vec<Match>) {
    for item in matches.iter() {
        let content = std::fs::read_to_string(&item.path).unwrap(); // ruleid: rust-file-read-in-loop
        process(content, item);
    }
}

fn process_cached(matches: Vec<Match>, path: &str) {
    let content = std::fs::read_to_string(path).unwrap();
    for item in matches.iter() {
        process(&content, item);
    }
}
