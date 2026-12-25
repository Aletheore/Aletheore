<?php
$bad = openssl_encrypt($data, "des-ede3-cbc", $key); // ruleid: weak-crypto-obsolete-algorithms
$badRc4 = openssl_encrypt($data, "rc4", $key); // ruleid: weak-crypto-obsolete-algorithms
$safe = openssl_encrypt($data, "aes-256-gcm", $key); // ok: weak-crypto-obsolete-algorithms
