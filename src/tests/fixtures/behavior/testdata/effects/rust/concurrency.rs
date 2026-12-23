use std::time::Duration;
async fn f(orcs: Orcs) {
    tokio::spawn(g());  // effect: spawn g
    tokio::time::sleep(Duration::from_secs(5)).await;  // effect: sleep Duration::from_secs(5)
    orcs.spawn(1);  // not an effect
}
