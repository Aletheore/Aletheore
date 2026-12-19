#include <microhttpd.h>
#include <mongoc/mongoc.h>

void search(struct MHD_Connection *connection, mongoc_collection_t *collection) {
    const char *raw_filter = MHD_lookup_connection_value(
        connection, MHD_GET_ARGUMENT_KIND, "filter");
    bson_error_t error;
    bson_t *filter = bson_new_from_json((const uint8_t *)raw_filter, -1, &error);
    mongoc_collection_find_with_opts(collection, filter, NULL, NULL); // ruleid: c-nosql-injection
}
