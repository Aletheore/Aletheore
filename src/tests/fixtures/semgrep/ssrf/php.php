<?php
// ruleid-next-line: ssrf-php-hint
file_get_contents($_GET["url"]);
// ok: ssrf-php-hint
file_get_contents("https://api.example.test/status");
