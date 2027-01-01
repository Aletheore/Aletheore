from google.cloud import pubsub_v1
from azure.servicebus import ServiceBusMessage
import paho.mqtt.client as mqtt
pub = pubsub_v1.PublisherClient()
m = mqtt.Client()
def f(sb):
    pub.publish("projects/p/topics/orders", b"x")  # effect: publish orders
    sb.get_queue_sender(queue_name="jobs").send_messages(ServiceBusMessage("x"))  # effect: publish jobs
    m.publish("sensors/1", "x")  # effect: publish sensors/1
