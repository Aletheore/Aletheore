#include <regex.h>

void check_input(const char *input) {
    regex_t pattern;
    regcomp(&pattern, "(a+)+$", REG_EXTENDED); // ruleid: regex-catastrophic-backtracking
    regcomp(&pattern, "a+$", REG_EXTENDED); // ok: regex-catastrophic-backtracking
}
