package a

import "github.com/segmentio/kafka-go"
func f(sock Sock) {
	w := &kafka.Writer{Topic: "orders"}
	w.WriteMessages(ctx, kafka.Message{})  // effect: publish orders
	sock.WriteMessages(ctx, 1)  // not an effect
}
