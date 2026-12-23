using Azure.Messaging.ServiceBus;
using Confluent.Kafka;
class S { ServiceBusClient sb; IProducer<Null, string> kafka; Sock sock;
  async Task F() {
    await sb.CreateSender("jobs").SendMessageAsync(m);  // effect: publish jobs
    await kafka.ProduceAsync("orders", m);  // effect: publish orders
    await sock.ProduceAsync("orders", m);  // not an effect
  }
}
