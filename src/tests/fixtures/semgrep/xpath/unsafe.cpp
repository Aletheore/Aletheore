#include <cstdlib>
#include <libxml/xpath.h>

void lookup(xmlXPathContextPtr context) {
    const char *query = std::getenv("QUERY_STRING");
    xmlXPathEvalExpression((const xmlChar *)query, context); // ruleid: cpp-xpath-injection
}
