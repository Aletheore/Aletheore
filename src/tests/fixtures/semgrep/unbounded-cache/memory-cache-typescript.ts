const cache: Record<string, string> = {}; // ruleid: cache-like-container-may-grow-unbounded
const bounded = new LRUCache<string, string>({ max: 128 }); // ok: cache-like-container-may-grow-unbounded
