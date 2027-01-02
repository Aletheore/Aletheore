#include <cstdio>
#include <cstdlib>
#include <libxml/HTMLparser.h>

void render(xmlDocPtr doc) {
    const char *query = std::getenv("QUERY_STRING");
    const xmlChar *safe = xmlEncodeSpecialChars(doc, (const xmlChar *)query);
    std::printf("Content-Type: text/html\r\n\r\n%s", safe); // ok: cpp-xss-taint
}
