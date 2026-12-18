<?php
$claims = jwt_decode($token, verify: false); // ruleid: jwt-verification-disabled
$url = "https://api.example/items?token=" . $token; // ruleid: jwt-token-in-url
$headers["Authorization"] = "Bearer " . $token;
