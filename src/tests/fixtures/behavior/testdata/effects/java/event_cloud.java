import org.springframework.context.ApplicationEventPublisher;
import org.springframework.context.event.EventListener;
import software.amazon.awssdk.services.sqs.SqsClient;
import org.eclipse.paho.client.mqttv3.MqttClient;
class S { ApplicationEventPublisher events; SqsClient sqs; MqttClient mqtt;
  void f() {
    events.publishEvent(new Paid(1));  // effect: publish Paid
    sqs.sendMessage(b -> b.queueUrl("jobs").messageBody("x"));  // effect: publish jobs
    mqtt.publish("sensors/1", m);  // effect: publish sensors/1
  }
  @EventListener  // effect: consume Paid
  void on(Paid p) {}
}
