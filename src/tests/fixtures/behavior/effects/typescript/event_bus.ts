import { EventBridgeClient, PutEventsCommand } from "@aws-sdk/client-eventbridge";
import { PubSub } from "@google-cloud/pubsub";
import { ServiceBusClient } from "@azure/service-bus";
const eb = new EventBridgeClient({}); const ps = new PubSub(); const sb = new ServiceBusClient("x");
export async function f() {
  await eb.send(new PutEventsCommand({ Entries: [{ EventBusName: "main" }] }));  // effect: publish main
  await ps.topic("orders").publishMessage({ data: Buffer.from("x") });  // effect: publish orders
  await sb.createSender("jobs").sendMessages({ body: 1 });  // effect: publish jobs
}
