<?php
// ruleid-next-line: sql-injection-php-hint
$db->query("SELECT * FROM accounts WHERE name = '" . $_GET["name"] . "'");
// ok: sql-injection-php-hint
$db->query("SELECT * FROM accounts WHERE name = ?", [$_GET["name"]]);
$name = $_POST["name"];
$sql = "SELECT * FROM accounts WHERE name = '" . $name . "'";
// ruleid-next-line: sql-injection-php-hint
$db->exec($sql);
