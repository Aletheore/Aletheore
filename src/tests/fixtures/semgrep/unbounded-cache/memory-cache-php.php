<?php
$cache = []; // ruleid: cache-like-container-may-grow-unbounded
$bounded = new LruCache(128); // ok: cache-like-container-may-grow-unbounded
