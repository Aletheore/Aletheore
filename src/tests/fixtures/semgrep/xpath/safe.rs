fn lookup(document: &sxd_document::dom::Document) {
    sxd_xpath::evaluate_xpath(document, "/root/user[@name='admin']").unwrap(); // ok: rust-xpath-injection
}
