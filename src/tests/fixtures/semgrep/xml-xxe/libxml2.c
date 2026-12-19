#include <libxml/parser.h>

void parse_untrusted(const char *xml, int length) {
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_NOENT); // ruleid: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_NONET | XML_PARSE_DTDLOAD); // ruleid: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_NONET); // ok: c-xml-external-entities-enabled
}
