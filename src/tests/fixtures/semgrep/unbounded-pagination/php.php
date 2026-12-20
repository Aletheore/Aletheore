<?php
while ($nextPageToken !== null) { // ruleid: unbounded-pagination-fetch-all
    $page = $client->list($nextPageToken);
    array_push($allItems, ...$page->items);
    $nextPageToken = $page->nextPageToken;
}
while ($nextPageToken !== null && $pageCount < MAX_PAGES) { // ok: unbounded-pagination-fetch-all
    $page = $client->list($nextPageToken);
    array_push($allItems, ...$page->items);
    $nextPageToken = $page->nextPageToken;
}
