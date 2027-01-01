#include <string>
#include <unordered_map>
std::unordered_map<std::string, int> cache; // ruleid: cache-like-container-may-grow-unbounded
auto bounded = LRUCache(128); // ok: cache-like-container-may-grow-unbounded
