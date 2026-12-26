#include <stdlib.h>
#include <libxml/xpath.h>

void lookup(xmlXPathContextPtr context) {
    const char *query = getenv("QUERY_STRING");
    xmlXPathEvalExpression((const xmlChar *)query, context); // ruleid: c-xpath-injection
}
