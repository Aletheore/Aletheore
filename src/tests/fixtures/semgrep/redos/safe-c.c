#include <regex.h>
#include <stdlib.h>

int handler(void) {
    regex_t pattern;
    regcomp(&pattern, "^[a-z0-9]+$", REG_EXTENDED);
    const char *value = getenv("QUERY_STRING");
    return regexec(&pattern, value, 0, NULL, 0); // ok: c-regex-redos-taint-hint
}
