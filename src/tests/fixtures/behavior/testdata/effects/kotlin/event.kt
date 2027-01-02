import org.springframework.kafka.core.KafkaTemplate
class S(val kafka: KafkaTemplate<String, String>, val sock: Sock) {
  fun f() {
    kafka.send("orders", "x")  // effect: publish orders
    sock.send("orders", "x")  // not an effect
  }
}
