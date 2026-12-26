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

void puts_header(void) {
    const char *query = getenv("QUERY_STRING");
    puts("Content-Type: text/html\r\n\r\n");
    printf("%s", query); // ruleid: c-xss-taint
}

void fputs_header(void) {
    const char *query = getenv("QUERY_STRING");
    fputs("Content-Type: text/html\r\n\r\n", stdout);
    printf("%s", query); // ruleid: c-xss-taint
}

void fputs_log(void) {
    const char *query = getenv("QUERY_STRING");
    fputs("Content-Type: text/html\r\n\r\n", stderr);
    printf("%s", query); // ok: c-xss-taint
}
