<?php
$object = unserialize($payload); // ruleid: php-unsafe-deserialization
$value = json_decode($payload); // ok: php-unsafe-deserialization
