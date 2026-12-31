const amqp = require("amqplib");
async function f(sock) {
  const ch = await (await amqp.connect("amqp://h")).createChannel();
  ch.sendToQueue("jobs", Buffer.from("x"));  // effect: publish jobs
  sock.sendToQueue("jobs");  // not an effect
}
