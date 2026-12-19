#include <stdio.h>
#include <stdlib.h>

void render(void) {
    const char *query = getenv("QUERY_STRING");
    printf("Content-Type: text/html\r\n\r\n%s", query); // ruleid: c-xss-taint
}
