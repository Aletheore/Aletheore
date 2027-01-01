use rdkafka::producer::{FutureProducer, FutureRecord};
async fn f(producer: FutureProducer, sock: Sock) {
    producer.send(FutureRecord::to("orders").payload("x").key("k"), t).await;  // effect: publish orders
    sock.send("orders").await;  // not an effect
}
