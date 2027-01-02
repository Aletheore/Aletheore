while (nextPageToken != null) { // ruleid: unbounded-pagination-fetch-all
    Page page = client.list(nextPageToken);
    allItems.addAll(page.items());
    nextPageToken = page.nextPageToken();
}
while (nextPageToken != null && pageCount < MAX_PAGES) { // ok: unbounded-pagination-fetch-all
    Page page = client.list(nextPageToken);
    allItems.addAll(page.items());
    nextPageToken = page.nextPageToken();
}
