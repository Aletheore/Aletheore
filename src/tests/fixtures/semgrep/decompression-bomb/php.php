<?php
$expanded = gzdecode($upload); // ruleid: unbounded-archive-extraction
$raw = gzinflate($compressed); // ruleid: unbounded-archive-extraction

$bounded = gzdecode($upload, MAX_ENTRY_BYTES); // ok: unbounded-archive-extraction
$boundedRaw = gzinflate($compressed, MAX_ENTRY_BYTES); // ok: unbounded-archive-extraction
