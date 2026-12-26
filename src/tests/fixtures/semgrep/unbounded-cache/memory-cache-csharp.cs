using System.Collections.Generic;
class CacheExample {
    void Run() {
        var cache = new Dictionary<string, string>(); // ruleid: cache-like-container-may-grow-unbounded
        var bounded = new MemoryCache(new MemoryCacheOptions { SizeLimit = 128 }); // ok: cache-like-container-may-grow-unbounded
    }
}
