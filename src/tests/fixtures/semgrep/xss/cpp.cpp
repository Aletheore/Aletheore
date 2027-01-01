#include <cstdio>
#include <cstdlib>

void render() {
    const char *query = std::getenv("QUERY_STRING");
    std::printf("Content-Type: text/html\r\n\r\n%s", query); // ruleid: cpp-xss-taint
}
