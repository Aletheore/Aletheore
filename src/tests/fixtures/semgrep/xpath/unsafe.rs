fn lookup(document: &sxd_document::dom::Document) {
    let expression = std::env::args().nth(1).unwrap_or_default();
    sxd_xpath::evaluate_xpath(document, &expression).unwrap(); // ruleid: rust-xpath-injection
}
