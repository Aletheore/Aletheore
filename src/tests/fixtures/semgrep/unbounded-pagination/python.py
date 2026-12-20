while next_page_token:  # ruleid: unbounded-pagination-fetch-all
    page = client.list(token=next_page_token)
    all_items.extend(page.items)
    next_page_token = page.next_page_token
while next_page_token and pages < MAX_PAGES: # ok: unbounded-pagination-fetch-all
    page = client.list(token=next_page_token)
    all_items.extend(page.items)
    next_page_token = page.next_page_token
