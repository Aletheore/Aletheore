using Microsoft.Extensions.Caching.Distributed;
class S { IDistributedCache cache; Dictionary<string, string> d;
  void F() {
    cache.SetString("user:1", "x");  // effect: write user:1
    cache.Remove("user:1");  // effect: delete user:1
    d.Remove("user:2");  // not an effect
  }
}
