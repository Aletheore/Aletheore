const cache = {}; // ruleid: cache-like-container-may-grow-unbounded
const bounded = new LRUCache({ max: 128 }); // ok: cache-like-container-may-grow-unbounded
