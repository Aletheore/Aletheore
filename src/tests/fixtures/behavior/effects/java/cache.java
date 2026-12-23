import org.springframework.data.redis.core.StringRedisTemplate;
class S { StringRedisTemplate redis;
  void f(java.util.Map<String, String> m) {
    redis.opsForValue().set("user:1", "x");  // effect: write user:1
    m.get("user:2");  // not an effect
  }
}
