#include <regex>

void handler(Request &request) {
    const auto value = request.url_params.get("value");
    std::regex_search(value, std::regex("(a+)+$")); // ruleid: cpp-regex-redos-taint-hint
    std::regex_search(value, std::regex("((a|b)+)+$", std::regex::icase)); // ruleid: cpp-regex-redos-taint-hint
}
