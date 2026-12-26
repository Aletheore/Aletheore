fn insecure() {
    let _client = reqwest::Client::builder() // ruleid: rust-tls-verification-disabled
        .danger_accept_invalid_certs(true)
        .build();
}

fn secure() {
    let _client = reqwest::Client::builder()
        .danger_accept_invalid_certs(false) // ok: rust-tls-verification-disabled
        .build();
}
