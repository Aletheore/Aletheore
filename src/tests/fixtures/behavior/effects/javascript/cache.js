const { createClient } = require("redis");
const redis = createClient();
async function f() {
  await redis.set("user:1", "x", { EX: 60 });  // effect: write user:1
  const m = new Map();
  m.set("user:2", "x");  // not an effect
}
