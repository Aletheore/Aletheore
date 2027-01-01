#include <bsoncxx/builder/basic/document.hpp>
#include <mongocxx/collection.hpp>

void search(mongocxx::collection& collection) {
    auto filter = bsoncxx::builder::basic::make_document(
        bsoncxx::builder::basic::kvp("status", "active"));
    collection.find(filter.view()); // ok: cpp-nosql-injection
}
