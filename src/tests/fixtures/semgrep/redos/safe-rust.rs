fn handler() {
    let value = std::env::var("QUERY_STRING").unwrap_or_default();
    let _ = regex::Regex::new("(a+)+$").unwrap().is_match(&value); // ok: rust-regex-redos-taint-hint
}
