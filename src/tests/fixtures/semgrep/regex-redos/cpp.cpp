#include <regex>

void check_input(const char *input) {
    std::regex pattern("(a|aa)+$"); // ruleid: regex-catastrophic-backtracking
    std::regex safe("a+$"); // ok: regex-catastrophic-backtracking
}
