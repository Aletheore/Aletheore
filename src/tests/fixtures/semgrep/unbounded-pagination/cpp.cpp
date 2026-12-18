while (nextPageToken) { // ruleid: unbounded-pagination-fetch-all
    auto page = client.list(nextPageToken);
    allItems.insert(allItems.end(), page.items.begin(), page.items.end());
    nextPageToken = page.nextPageToken;
}
while (nextPageToken && pageCount < MAX_PAGES) {
    auto page = client.list(nextPageToken);
    allItems.insert(allItems.end(), page.items.begin(), page.items.end());
    nextPageToken = page.nextPageToken;
}
