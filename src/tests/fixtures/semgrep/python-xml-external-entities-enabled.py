from lxml import etree


def unsafe_parser():
    return etree.XMLParser(resolve_entities=True)  # ruleid: python-xml-external-entities-enabled


def safe_parser():
    return etree.XMLParser(resolve_entities=False)  # ok: python-xml-external-entities-enabled
