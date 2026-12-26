#include <cstdio>
#include <cstdlib>

void render() {
    const char *query = std::getenv("QUERY_STRING");
    std::printf("Content-Type: text/html\r\n\r\n");
    std::printf("%s", query); // ruleid: cpp-xss-taint
}

void plain_text() {
    const char *query = std::getenv("QUERY_STRING");
    std::printf("Content-Type: text/plain\r\n\r\n");
    std::printf("%s", query); // ok: cpp-xss-taint
}

void no_content_type() {
    const char *query = std::getenv("QUERY_STRING");
    std::printf("%s", query); // ok: cpp-xss-taint
}

void header_after_body() {
    const char *query = std::getenv("QUERY_STRING");
    std::printf("%s", query); // ok: cpp-xss-taint
    std::printf("Content-Type: text/html\r\n\r\n");
}

void puts_header() {
    const char *query = std::getenv("QUERY_STRING");
    std::puts("Content-Type: text/html\r\n\r\n");
    std::printf("%s", query); // ruleid: cpp-xss-taint
}

void fputs_header() {
    const char *query = std::getenv("QUERY_STRING");
    std::fputs("Content-Type: text/html\r\n\r\n", stdout);
    std::printf("%s", query); // ruleid: cpp-xss-taint
}

void fputs_log() {
    const char *query = std::getenv("QUERY_STRING");
    std::fputs("Content-Type: text/html\r\n\r\n", stderr);
    std::printf("%s", query); // ok: cpp-xss-taint
}
