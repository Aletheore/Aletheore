#include <libxml/xpath.h>

void lookup(xmlXPathContextPtr context) {
    xmlXPathEvalExpression((const xmlChar *)"/root/user", context); // ok: c-xpath-injection
}
