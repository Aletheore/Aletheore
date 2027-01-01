// ruleid-next-line: ssrf-rust-hint
reqwest::get(std::env::args().nth(1).unwrap());
// ok: ssrf-rust-hint
reqwest::get("https://api.example.test/status");
let parsed_url = reqwest::Url::parse(&std::env::args().nth(1).unwrap()).unwrap();
// ruleid-next-line: ssrf-rust-hint
reqwest::get(parsed_url);
