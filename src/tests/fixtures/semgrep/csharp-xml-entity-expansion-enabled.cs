class XmlEntities
{
    void Insecure(System.Xml.XmlReaderSettings settings)
    {
        settings.DtdProcessing = System.Xml.DtdProcessing.Parse; // ruleid: csharp-xml-entity-expansion-enabled
    }

    void Secure(System.Xml.XmlReaderSettings settings)
    {
        settings.DtdProcessing = System.Xml.DtdProcessing.Prohibit; // ok: csharp-xml-entity-expansion-enabled
    }
}
