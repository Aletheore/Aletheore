<?php

function testRequestBodyRead($request) {
    return $request->getContent(); // ok: unbounded-request-stream-read
}
