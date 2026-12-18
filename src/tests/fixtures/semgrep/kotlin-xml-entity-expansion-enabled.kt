class XmlEntities {
    fun insecure(factory: javax.xml.parsers.DocumentBuilderFactory) {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", true) // ruleid: kotlin-xml-entity-expansion-enabled
        factory.setFeature("http://xml.org/sax/features/external-parameter-entities", true) // ruleid: kotlin-xml-entity-expansion-enabled
    }

    fun secure(factory: javax.xml.parsers.DocumentBuilderFactory) {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false) // ok: kotlin-xml-entity-expansion-enabled
        factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false) // ok: kotlin-xml-entity-expansion-enabled
    }
}
