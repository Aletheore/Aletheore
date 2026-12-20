<?php
// ruleid-next-line: path-traversal-php-hint
file_get_contents($_GET["path"]);
// ruleid-next-line: path-traversal-php-hint
file_get_contents(filter_input(INPUT_GET, "path"));
// ok: path-traversal-php-hint
file_get_contents("/srv/data/report.txt");
$payload = json_decode(file_get_contents("php://input"));
// ruleid-next-line: path-traversal-php-hint
file_get_contents($payload->path);
