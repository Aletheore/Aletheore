const params = new URLSearchParams(window.location.search);
document.evaluate(params.get("path"), document, null, XPathResult.ANY_TYPE, null); // ruleid: javascript-xpath-injection
document.evaluate("//user[@name=$name]", document, null, XPathResult.ANY_TYPE, null); // ok: javascript-xpath-injection
