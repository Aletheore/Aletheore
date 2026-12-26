#include <libxml/parser.h>

void parse_untrusted(const char *xml, int length) {
    xmlReadDoc(reinterpret_cast<const xmlChar *>(xml), "input.xml", nullptr, XML_PARSE_DTDLOAD); // ruleid: cpp-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", nullptr, XML_PARSE_DTDATTR | XML_PARSE_NONET); // ruleid: cpp-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", nullptr, XML_PARSE_DTDVALID); // ruleid: cpp-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", nullptr, XML_PARSE_DTDVALID | XML_PARSE_NO_XXE); // ok: cpp-xml-external-entities-enabled
    xmlReadMemory(xml, length, "input.xml", nullptr, XML_PARSE_NOENT | XML_PARSE_NO_XXE); // ok: cpp-xml-external-entities-enabled
    xmlCtxtReadFile(ctxt, "input.xml", nullptr, XML_PARSE_DTDLOAD | XML_PARSE_NO_XXE); // ok: cpp-xml-external-entities-enabled
    xmlParserCtxtPtr ctxt = xmlNewParserCtxt();
    xmlCtxtReadDoc(ctxt, reinterpret_cast<const xmlChar *>(xml), "input.xml", nullptr, XML_PARSE_NONET | XML_PARSE_NOENT); // ruleid: cpp-xml-external-entities-enabled
    xmlCtxtReadMemory(ctxt, xml, length, "input.xml", nullptr, XML_PARSE_DTDLOAD); // ruleid: cpp-xml-external-entities-enabled
    xmlCtxtSetOptions(ctxt, XML_PARSE_NOENT); // ruleid: cpp-xml-external-entities-enabled
    xmlCtxtUseOptions(ctxt, XML_PARSE_NONET | XML_PARSE_DTDLOAD); // ruleid: cpp-xml-external-entities-enabled
    xmlCtxtSetOptions(ctxt, XML_PARSE_DTDATTR | XML_PARSE_NONET); // ruleid: cpp-xml-external-entities-enabled
    xmlCtxtReadMemory(ctxt, xml, length, "input.xml", nullptr, XML_PARSE_NONET); // ok: cpp-xml-external-entities-enabled
}

void enable_global_entities() {
    xmlSubstituteEntitiesDefault(1); // ruleid: cpp-xml-external-entities-enabled
}
