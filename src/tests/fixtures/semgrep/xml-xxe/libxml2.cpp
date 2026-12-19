#include <libxml/parser.h>

void parse_untrusted(const char *xml, int length) {
    xmlReadMemory(xml, length, "input.xml", nullptr, XML_PARSE_NOENT); // ruleid: cpp-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", nullptr, XML_PARSE_NONET | XML_PARSE_DTDLOAD); // ruleid: cpp-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", nullptr, XML_PARSE_NONET); // ok: cpp-xml-external-entities-enabled
}
