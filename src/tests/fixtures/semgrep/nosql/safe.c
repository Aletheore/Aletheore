#include <mongoc/mongoc.h>

void search(mongoc_collection_t *collection) {
    bson_t *filter = BCON_NEW("status", BCON_UTF8("active"));
    mongoc_collection_find_with_opts(collection, filter, NULL, NULL); // ok: c-nosql-injection
}
