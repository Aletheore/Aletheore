// ruleid-next-line: ssrf-rust-hint
reqwest::get(std::env::args().nth(1).unwrap());
// ok: ssrf-rust-hint
reqwest::get("https://api.example.test/status");
