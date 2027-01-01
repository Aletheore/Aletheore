<?php
$claims = jwt_decode($token, verify: false); // ruleid: jwt-verification-disabled
$url = "https://api.example/items?token=" . $token; // ruleid: jwt-token-in-url
jwt_verify($token, $key); // ok: jwt-verification-disabled
$headers["Authorization"] = "Bearer " . $token; // ok: jwt-token-in-url
