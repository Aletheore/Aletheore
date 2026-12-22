fn handler() {
    let value = std::env::var("QUERY_STRING").unwrap_or_default();
    let _ = fancy_regex::Regex::new("(a+)+$").unwrap().is_match(&value); // ruleid: rust-regex-redos-taint-hint
    let _ = fancy_regex::Regex::new("((a|b)+)+$").unwrap().is_match(&value); // ruleid: rust-regex-redos-taint-hint
}
