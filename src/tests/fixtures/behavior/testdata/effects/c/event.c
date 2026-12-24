#include <librdkafka/rdkafka.h>
void f(rd_kafka_t *rk, struct sock *s) {
  rd_kafka_topic_t *t = rd_kafka_topic_new(rk, "orders", NULL);
  rd_kafka_produce(t, -1, 0, "x", 1, NULL, 0, NULL);  // effect: publish orders
  sock_produce(s, "orders");  // not an effect
}
