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
$root = "/srv/data";
$candidate = $root . DIRECTORY_SEPARATOR . $_GET["path"];
if (str_starts_with(realpath($candidate), realpath($root) . DIRECTORY_SEPARATOR)) {
    // ok: path-traversal-php-hint
    file_get_contents($candidate);
}
