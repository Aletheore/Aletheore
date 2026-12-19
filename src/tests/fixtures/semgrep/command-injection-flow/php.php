<?php
system("sh -c '" . $_GET["command"] . "'"); // ruleid: command-injection-php-hint
system("sh -c '" . $_ENV["COMMAND"] . "'"); // ruleid: command-injection-php-hint
system("sh -c 'git show " . escapeshellarg($_GET["revision"]) . "'"); // ok: command-injection-php-hint
system("git status"); // ok: command-injection-php-hint
$safeCount = (int) $_ENV["COUNT"];
// ok: command-injection-php-hint
system("sh -c 'echo " . $safeCount . "'");
