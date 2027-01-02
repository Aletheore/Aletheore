<?php
$value = $_GET["value"];
preg_match('/^[a-z0-9]+$/', $value); // ok: php-regex-redos-taint-hint
