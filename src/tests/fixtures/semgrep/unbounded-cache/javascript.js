const responseCache = new Map(); // ruleid: javascript-unbounded-cache
function saveResponse(key, value) {
  responseCache.set(key, value);
}

const boundedCache = new LRUCache({ max: 100 });
