import { Kafka } from "kafkajs";
const producer = new Kafka({ brokers: [] }).producer();
export async function f(sock: Sock) {
  await producer.send({ topic: "orders", messages: [] });  // effect: publish orders
  sock.send({ topic: "orders" });  // not an effect
}
