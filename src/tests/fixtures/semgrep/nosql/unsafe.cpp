#include <mongocxx/collection.hpp>
#include <crow.h>

void search(const crow::request& req, mongocxx::collection& collection) {
    auto filter = bsoncxx::from_json(req.body);
    collection.find(filter.view()); // ruleid: cpp-nosql-injection
}
