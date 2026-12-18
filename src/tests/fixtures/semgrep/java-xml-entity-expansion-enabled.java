class XmlEntities {
    void insecure(javax.xml.parsers.DocumentBuilderFactory factory) throws Exception {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", true); // ruleid: java-xml-entity-expansion-enabled
    }

    void secure(javax.xml.parsers.DocumentBuilderFactory factory) throws Exception {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false); // ok: java-xml-entity-expansion-enabled
    }
}
