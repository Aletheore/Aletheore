use pay::pay_client::PayClient;
async fn f(repo: Repo) {
    let mut client = PayClient::connect("http://x").await.unwrap();
    client.refund(r).await;  // effect: call Pay.refund
    repo.refund(r).await;  // not an effect
}
