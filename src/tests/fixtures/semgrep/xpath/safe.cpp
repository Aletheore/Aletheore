#include <libxml/xpath.h>

void lookup(xmlXPathContextPtr context) {
    xmlXPathEvalExpression((const xmlChar *)"/root/user", context); // ok: cpp-xpath-injection
}
