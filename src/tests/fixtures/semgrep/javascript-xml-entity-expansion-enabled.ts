function unsafeXml(libxmljs, xml) {
    // ruleid-next-line: javascript-xml-external-entities-enabled
    return libxmljs.parseXmlString(xml, { noent: true, noblanks: true });
}

function unsafeXmlDocument(libxmljs, xml) {
    // ruleid-next-line: javascript-xml-external-entities-enabled
    return libxmljs.parseXml(xml, { noent: true });
}

function safeXml(libxmljs, xml) {
    // ok: javascript-xml-external-entities-enabled
    return libxmljs.parseXmlString(xml, { noent: false });
}

function safeDefault(libxmljs, xml) {
    // ok: javascript-xml-external-entities-enabled
    return libxmljs.parseXml(xml);
}
