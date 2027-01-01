from lxml import etree


def find_user(request, document):
    return document.xpath("//user[@name='" + request.args.get("name") + "']")  # ruleid: python-xpath-injection


def find_user_with_variable(document, name):
    return document.xpath("//user[@name=$name]", name=name)  # ok: python-xpath-injection
