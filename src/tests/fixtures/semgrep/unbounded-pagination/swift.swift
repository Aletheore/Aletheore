while let nextPageToken { // ruleid: unbounded-pagination-fetch-all
    let page = client.list(nextPageToken)
    allItems.append(contentsOf: page.items)
    nextPageToken = page.nextPageToken
}
while let nextPageToken, pageCount < MAX_PAGES { // ok: unbounded-pagination-fetch-all
    let page = client.list(nextPageToken)
    allItems.append(contentsOf: page.items)
    nextPageToken = page.nextPageToken
}
