async fn f(q: Queue) {
    let client = reqwest::Client::new();
    client.post("https://x.io/pay").send().await;  // effect: POST /pay
    q.post("x").send();  // not an effect
}
