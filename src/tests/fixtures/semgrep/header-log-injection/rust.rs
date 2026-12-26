// ok: header-log-injection-rust-hint
HeaderValue::from_str(&std::env::args().nth(1).unwrap());
// ok: header-log-injection-rust-hint
HeaderValue::from_bytes(std::env::args().nth(1).unwrap().as_bytes());
// ok: header-log-injection-rust-hint
HeaderValue::from_static("safe");
let value = std::env::args().nth(1).unwrap();
// ruleid-next-line: header-log-injection-rust-hint
tracing::info!("user value: {}", value);
