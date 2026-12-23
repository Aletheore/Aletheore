const PgBoss = require("pg-boss"); const { Queue } = require("bullmq"); const mqtt = require("mqtt");
const EventEmitter = require("events");
const boss = new PgBoss("x"); const mail = new Queue("mail"); const m = mqtt.connect("x"); const bus = new EventEmitter();
async function f() {
  await boss.send("reports", {});  // effect: publish reports
  await mail.add("welcome", {});  // effect: publish mail
  m.publish("sensors/1", "x");  // effect: publish sensors/1
  bus.emit("paid", 1);  // effect: publish paid
}
