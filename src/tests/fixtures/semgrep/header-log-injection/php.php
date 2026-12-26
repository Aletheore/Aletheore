<?php
// ruleid-next-line: header-log-injection-php-hint
header("X-Name: " . $_GET["name"]);
// ok: header-log-injection-php-hint
header("X-Name: safe");
