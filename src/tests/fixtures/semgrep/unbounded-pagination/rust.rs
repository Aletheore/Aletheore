fn scan(mut next_page_token: String) {
    while !next_page_token.is_empty() { // ruleid: unbounded-pagination-fetch-all
        let page = client.list(&next_page_token);
        all_items.extend(page.items);
        next_page_token = page.next_page_token;
    }
    while !next_page_token.is_empty() && page_count < MAX_PAGES { // ok: unbounded-pagination-fetch-all
        let page = client.list(&next_page_token);
        all_items.extend(page.items);
        next_page_token = page.next_page_token;
    }
}
