<?php
$token = JWT::encode(['sub' => $userId], $key, 'HS256'); // ruleid: jwt-inline-claims-missing-expiry-hint
$token = JWT::encode(['sub' => $userId, 'exp' => $expiry], $key, 'HS256'); // ok: jwt-inline-claims-missing-expiry-hint
