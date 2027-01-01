import javax.xml.parsers.DocumentBuilderFactory
import javax.xml.stream.XMLInputFactory

class XmlEntities {
    fun insecure(factory: DocumentBuilderFactory) {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", true) // ruleid: kotlin-xml-entity-expansion-enabled
        factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", true) // ruleid: kotlin-xml-entity-expansion-enabled
        factory.setXIncludeAware(true) // ruleid: kotlin-xml-entity-expansion-enabled
    }

    fun insecureStax(factory: XMLInputFactory) {
        factory.setProperty(XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, true) // ruleid: kotlin-xml-entity-expansion-enabled
        factory.setProperty("javax.xml.stream.supportDTD", true) // ruleid: kotlin-xml-entity-expansion-enabled
    }

    fun secure(factory: DocumentBuilderFactory, stax: XMLInputFactory) {
        factory.setFeature("http://xml.org/sax/features/external-general-entities", false) // ok: kotlin-xml-entity-expansion-enabled
        factory.setXIncludeAware(false) // ok: kotlin-xml-entity-expansion-enabled
        factory.setProperty(XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, false) // ok: kotlin-xml-entity-expansion-enabled
    }
}
