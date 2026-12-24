import Redis from "ioredis";
const redis = new Redis();
export async function f(m: Map<string, string>) {
  await redis.setex("user:1", 60, "x");  // effect: write user:1
  await redis.del("user:1");  // effect: delete user:1
  m.get("user:2");  // not an effect
}
