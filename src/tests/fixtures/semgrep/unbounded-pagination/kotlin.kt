while (nextPageToken != null) { // ruleid: unbounded-pagination-fetch-all
    val page = client.list(nextPageToken)
    allItems.addAll(page.items)
    nextPageToken = page.nextPageToken
}
while (nextPageToken != null && pageCount < MAX_PAGES) {
    val page = client.list(nextPageToken)
    allItems.addAll(page.items)
    nextPageToken = page.nextPageToken
}
