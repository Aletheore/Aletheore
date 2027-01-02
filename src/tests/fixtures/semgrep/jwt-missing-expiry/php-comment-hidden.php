<?php
$token = JWT::encode(["sub" => $userId, /* "exp" => $fakeExpiry */], $key, "HS256"); // ruleid: jwt-inline-claims-missing-expiry-hint
$expiring = JWT::encode(["sub" => $userId, "exp" => $expiry /* claim policy */], $key, "HS256"); // ok: jwt-inline-claims-missing-expiry-hint
