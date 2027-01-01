from lxml import etree


def unsafe_parser():
    return etree.XMLParser(resolve_entities=True)  # ruleid: python-xml-external-entities-enabled


def safe_parser():
    return etree.XMLParser(resolve_entities=False)  # ok: python-xml-external-entities-enabled


def dtd_enabled_parser():
    return etree.XMLParser(load_dtd=True)  # ruleid: python-xml-external-entities-enabled


def safe_dtd_parser():
    return etree.XMLParser(load_dtd=False)  # ok: python-xml-external-entities-enabled


def unsafe_sax_parser(parser):
    parser.setFeature("http://xml.org/sax/features/external-general-entities", True)  # ruleid: python-xml-external-entities-enabled


def safe_sax_parser(parser):
    parser.setFeature("http://xml.org/sax/features/external-general-entities", False)  # ok: python-xml-external-entities-enabled
