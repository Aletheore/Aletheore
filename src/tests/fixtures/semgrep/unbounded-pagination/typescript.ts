while (nextPageToken) { // ruleid: unbounded-pagination-fetch-all
  const page = await client.list({ pageToken: nextPageToken });
  allItems.push(...page.items);
  nextPageToken = page.nextPageToken;
}
while (nextPageToken && pageCount < MAX_PAGES) { // ok: unbounded-pagination-fetch-all
  const page = await client.list({ pageToken: nextPageToken });
  allItems.push(...page.items);
  nextPageToken = page.nextPageToken;
}
