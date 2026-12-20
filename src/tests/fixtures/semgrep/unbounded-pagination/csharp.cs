while (nextPageToken != null) { // ruleid: unbounded-pagination-fetch-all
    var page = client.List(nextPageToken);
    allItems.AddRange(page.Items);
    nextPageToken = page.NextPageToken;
}
while (nextPageToken != null && pageCount < MAX_PAGES) { // ok: unbounded-pagination-fetch-all
    var page = client.List(nextPageToken);
    allItems.AddRange(page.Items);
    nextPageToken = page.NextPageToken;
}
