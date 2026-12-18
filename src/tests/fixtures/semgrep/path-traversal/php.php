<?php
// ruleid-next-line: path-traversal-php-hint
file_get_contents($_GET["path"]);
// ok: path-traversal-php-hint
file_get_contents("/srv/data/report.txt");
