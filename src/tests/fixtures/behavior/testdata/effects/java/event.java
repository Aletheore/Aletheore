import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.annotation.KafkaListener;
class S { KafkaTemplate<String, String> kafka; Sock sock;
  void f() {
    kafka.send("orders", "x");  // effect: publish orders
    sock.send("orders", "x");  // not an effect
  }
  @KafkaListener(topics = "orders")  // effect: consume orders
  void on(String m) {}
}
