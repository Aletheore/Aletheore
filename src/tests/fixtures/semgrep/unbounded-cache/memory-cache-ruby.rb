cache = {} # ruleid: cache-like-container-may-grow-unbounded
bounded = LRUCache.new(max_size: 128) # ok: cache-like-container-may-grow-unbounded
