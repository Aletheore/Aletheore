<?php
function read_body($request) {
    $body = $request->getContent(); // ruleid: unbounded-request-stream-read
    $raw = $request->getBody()->getContents(); // ruleid: unbounded-request-stream-read
    return $body;
}

function read_chunk($request) {
    return $request->getBody()->read(1024); // ok: unbounded-request-stream-read
}
