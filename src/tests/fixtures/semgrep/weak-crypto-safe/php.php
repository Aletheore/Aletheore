<?php
// ok: weak-crypto-ecb
$mode = 'aes-256-gcm';
// ok: weak-crypto-prng
$token = random_bytes(32);
// ok: weak-crypto-static-iv
$iv = random_bytes(12);
// ok: weak-crypto-static-salt
$salt = random_bytes(16);
// ok: weak-crypto-md5-sha1
$digest = hash('sha256', 'value');
// ok: weak-crypto-short-key
$key = random_bytes(32);
