package sample
func scan(nextPageToken string) {
    for nextPageToken != "" { // ruleid: unbounded-pagination-fetch-all
        page := client.List(nextPageToken)
        allItems = append(allItems, page.Items...)
        nextPageToken = page.NextPageToken
    }
    for nextPageToken != "" && pageCount < MaxPages { // ok: unbounded-pagination-fetch-all
        page := client.List(nextPageToken)
        allItems = append(allItems, page.Items...)
        nextPageToken = page.NextPageToken
    }
}
