#include <libxml/parser.h>

void parse_untrusted(const char *xml, int length) {
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_NOENT); // ruleid: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_NONET | XML_PARSE_DTDLOAD); // ruleid: c-xml-external-entities-enabled
    xmlReadDoc((const xmlChar *)xml, "input.xml", NULL, XML_PARSE_NOENT); // ruleid: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_DTDATTR | XML_PARSE_NONET); // ruleid: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_DTDVALID); // ruleid: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_DTDATTR | XML_PARSE_NO_XXE); // ok: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_NOENT | XML_PARSE_NO_XXE); // ok: c-xml-external-entities-enabled
    xmlReadFile("input.xml", NULL, XML_PARSE_DTDLOAD | XML_PARSE_NO_XXE); // ok: c-xml-external-entities-enabled
    xmlParserCtxtPtr ctxt = xmlNewParserCtxt();
    xmlCtxtReadMemory(ctxt, xml, length, "input.xml", NULL, XML_PARSE_NONET | XML_PARSE_NOENT); // ruleid: c-xml-external-entities-enabled
    xmlCtxtReadFile(ctxt, "input.xml", NULL, XML_PARSE_DTDLOAD); // ruleid: c-xml-external-entities-enabled
    xmlCtxtSetOptions(ctxt, XML_PARSE_NOENT | XML_PARSE_NONET); // ruleid: c-xml-external-entities-enabled
    xmlCtxtUseOptions(ctxt, XML_PARSE_DTDLOAD); // ruleid: c-xml-external-entities-enabled
    xmlCtxtSetOptions(ctxt, XML_PARSE_DTDVALID | XML_PARSE_NONET); // ruleid: c-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", NULL, XML_PARSE_NONET); // ok: c-xml-external-entities-enabled
    xmlCtxtReadMemory(ctxt, xml, length, "input.xml", NULL, XML_PARSE_NONET); // ok: c-xml-external-entities-enabled
}

void unsafe_global_defaults(void) {
    xmlSubstituteEntitiesDefault(1); // ruleid: c-xml-external-entities-enabled
    xmlThrDefLoadExtDtdDefaultValue(1); // ruleid: c-xml-external-entities-enabled
}
