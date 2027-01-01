import Kafka
import Foundation
func f(producer: KafkaProducer, sock: Sock) throws {
  try producer.send(KafkaProducerMessage(topic: "orders", value: "x"))  // effect: publish orders
  NotificationCenter.default.post(name: .paid, object: nil)  // effect: publish paid
  sock.send("orders")  // not an effect
}
