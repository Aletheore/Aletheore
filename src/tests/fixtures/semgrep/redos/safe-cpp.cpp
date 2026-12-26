#include <regex>

void handler(Request &request) {
    const auto value = request.url_params.get("value");
    std::regex_search(value, std::regex("^[a-z0-9]+$")); // ok: cpp-regex-redos-taint-hint
}
