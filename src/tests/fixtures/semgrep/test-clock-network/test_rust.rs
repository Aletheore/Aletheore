#[test]
fn network() {
    reqwest::get("https://example.invalid"); // ruleid: test-network-or-clock-dependency
    fake_client.get("/local");
}
