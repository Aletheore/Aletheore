<?php
// ruleid-next-line: ssrf-php-hint
file_get_contents($_GET["url"]);
// ok: ssrf-php-hint
file_get_contents("https://api.example.test/status");
// curl_init configures a transfer but does not send it by itself.
$unusedHandle = curl_init($_GET["url"]);
// ok: ssrf-php-hint -- the configured handle is never executed
$activeHandle = curl_init($_GET["url"]); // ruleid: ssrf-php-hint
curl_exec($activeHandle);
$configuredHandle = curl_init();
// ruleid-next-line: ssrf-php-hint
curl_setopt($configuredHandle, CURLOPT_URL, $_POST["url"]);
curl_exec($configuredHandle);
