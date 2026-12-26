#include <stdlib.h>
struct item { int value; };
void cache(void) {
    struct item *cache = calloc(1, sizeof(*cache)); /* ruleid: cache-like-container-may-grow-unbounded */
    struct item *bounded = bounded_cache_create(64); /* ok: cache-like-container-may-grow-unbounded */
}
