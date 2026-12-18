while (nextPageToken != NULL) { /* ruleid: unbounded-pagination-fetch-all */
    Page page = client.getPage(nextPageToken);
    items[itemCount++] = page.item;
    nextPageToken = page.nextPageToken;
}
while (nextPageToken != NULL && pageCount < MAX_PAGES) {
    Page page = client.getPage(nextPageToken);
    items[itemCount++] = page.item;
    nextPageToken = page.nextPageToken;
}
