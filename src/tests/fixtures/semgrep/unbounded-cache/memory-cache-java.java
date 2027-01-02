import java.util.HashMap;
import java.util.Map;

class CacheExample {
    Map<String, String> cache = new HashMap<>(); // ruleid: cache-like-container-may-grow-unbounded
    Cache<String, String> bounded = Caffeine.newBuilder().maximumSize(128).build(); // ok: cache-like-container-may-grow-unbounded
}
