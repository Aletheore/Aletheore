// ruleid-next-line: header-log-injection-rust-hint
HeaderValue::from_str(&std::env::args().nth(1).unwrap());
// ok: header-log-injection-rust-hint
HeaderValue::from_static("safe");
