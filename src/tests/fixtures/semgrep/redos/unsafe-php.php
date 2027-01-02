<?php
$value = $_GET["value"];
preg_match('/(a+)+$/', $value); // ruleid: php-regex-redos-taint-hint
preg_match('/((a|b)+)+$/', $value); // ruleid: php-regex-redos-taint-hint
