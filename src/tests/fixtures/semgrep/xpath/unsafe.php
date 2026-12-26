<?php
$xpath->query("//user[@name='" . $_GET['name'] . "']"); // ruleid: php-xpath-injection
$xpath->query("//user[@name='fixed']"); // ok: php-xpath-injection
