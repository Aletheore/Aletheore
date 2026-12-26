async function f(client) {
  await fetch("https://x.io/pay", { method: "POST" });  // effect: POST /pay
  client.fetch("job");  // not an effect
}
