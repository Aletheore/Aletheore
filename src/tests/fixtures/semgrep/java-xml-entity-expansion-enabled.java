class XmlEntities {
    void insecure(javax.xml.parsers.DocumentBuilderFactory factory) throws Exception {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", true); // ruleid: java-xml-entity-expansion-enabled
    }

    void secure(javax.xml.parsers.DocumentBuilderFactory factory) throws Exception {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false); // ok: java-xml-entity-expansion-enabled
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false); // ok: java-xml-entity-expansion-enabled
        factory.setXIncludeAware(false); // ok: java-xml-entity-expansion-enabled
    }

    void insecureStax(javax.xml.stream.XMLInputFactory factory) {
        factory.setProperty(javax.xml.stream.XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, true); // ruleid: java-xml-entity-expansion-enabled
        factory.setProperty("javax.xml.stream.supportDTD", true); // ruleid: java-xml-entity-expansion-enabled
    }

    void secureStax(javax.xml.stream.XMLInputFactory factory) {
        factory.setProperty(javax.xml.stream.XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, false); // ok: java-xml-entity-expansion-enabled
        factory.setProperty("javax.xml.stream.supportDTD", false); // ok: java-xml-entity-expansion-enabled
    }

    void insecureExternalDtd(javax.xml.parsers.DocumentBuilderFactory factory) throws Exception {
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", true); // ruleid: java-xml-entity-expansion-enabled
        factory.setXIncludeAware(true); // ruleid: java-xml-entity-expansion-enabled
    }
}
