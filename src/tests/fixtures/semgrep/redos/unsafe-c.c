#include <regex.h>
#include <stdlib.h>

int handler(void) {
    regex_t pattern;
    regcomp(&pattern, "(a+)+$", REG_EXTENDED);
    const char *value = getenv("QUERY_STRING");
    int first = regexec(&pattern, value, 0, NULL, 0); // ruleid: c-regex-redos-taint-hint
    regcomp(&pattern, "((a|b)+)+$", REG_EXTENDED);
    return first + regexec(&pattern, value, 0, NULL, 0); // ruleid: c-regex-redos-taint-hint
}
