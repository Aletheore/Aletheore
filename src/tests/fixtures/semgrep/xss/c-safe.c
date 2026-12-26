#include <stdio.h>
#include <stdlib.h>
#include <libxml/HTMLparser.h>

void render(xmlDocPtr doc) {
    const char *query = getenv("QUERY_STRING");
    const xmlChar *safe = xmlEncodeSpecialChars(doc, (const xmlChar *)query);
    printf("Content-Type: text/html\r\n\r\n%s", safe); // ok: c-xss-taint
}
