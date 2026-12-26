pub fn parse(input: &str) -> Value {
    serde_json::from_str(input).unwrap() // ruleid: rust-panic-unwrap
}

pub fn parse_safe(input: &str) -> Result<Value, serde_json::Error> {
    serde_json::from_str(input)
}
