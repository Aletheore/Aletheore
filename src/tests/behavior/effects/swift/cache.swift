import RediStack
func f(redis: RedisClient, m: Settings) {
  redis.set("user:1", to: "x")  // effect: write user:1
  m.set("user:2", to: "x")  // not an effect
}
