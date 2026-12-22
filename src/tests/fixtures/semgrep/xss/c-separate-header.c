#include <stdio.h>
#include <stdlib.h>

void render(void) {
    const char *query = getenv("QUERY_STRING");
    printf("Content-Type: text/html\r\n\r\n");
    printf("%s", query); // ruleid: c-xss-taint
}

void plain_text(void) {
    const char *query = getenv("QUERY_STRING");
    printf("Content-Type: text/plain\r\n\r\n");
    printf("%s", query); // ok: c-xss-taint
}

void no_content_type(void) {
    const char *query = getenv("QUERY_STRING");
    printf("%s", query); // ok: c-xss-taint
}

void header_after_body(void) {
    const char *query = getenv("QUERY_STRING");
    printf("%s", query); // ok: c-xss-taint
    printf("Content-Type: text/html\r\n\r\n");
}
