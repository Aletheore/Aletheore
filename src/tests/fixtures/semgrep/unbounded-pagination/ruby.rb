while next_page_token # ruleid: unbounded-pagination-fetch-all
  page = client.list(next_page_token)
  all_items.concat(page.items)
  next_page_token = page.next_page_token
end
while next_page_token && page_count < MAX_PAGES # ok: unbounded-pagination-fetch-all
  page = client.list(next_page_token)
  all_items.concat(page.items)
  next_page_token = page.next_page_token
end
