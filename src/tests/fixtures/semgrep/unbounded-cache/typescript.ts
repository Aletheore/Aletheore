const memoCache = new Map<string, Result>(); // ruleid: javascript-unbounded-cache
memoCache.set(key, value);

const boundedCache = new LRUCache<string, Result>({ max: 100 });
