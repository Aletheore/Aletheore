<?php
// ruleid-next-line: sql-injection-php-hint
$db->query("SELECT * FROM accounts WHERE name = '" . $_GET["name"] . "'");
// ok: sql-injection-php-hint
$db->query("SELECT * FROM accounts WHERE name = ?", [$_GET["name"]]);
$name = $_POST["name"];
$sql = "SELECT * FROM accounts WHERE name = '" . $name . "'";
// ruleid-next-line: sql-injection-php-hint
$db->exec($sql);
$rawQuery = "SELECT * FROM accounts WHERE name = '" . $_REQUEST["name"] . "'";
// ruleid-next-line: sql-injection-php-hint
$pdo->query($rawQuery);
$safeId = (int) $_GET["id"];
// ok: sql-injection-php-hint
$db->query("SELECT * FROM accounts WHERE id = " . $safeId);
$safeFloat = floatval($_GET["score"]);
// ok: sql-injection-php-hint
$db->query("SELECT * FROM accounts WHERE score = " . $safeFloat);
$cookie = $_COOKIE["name"];
// ruleid-next-line: sql-injection-php-hint
$db->query("SELECT * FROM accounts WHERE name = '" . $cookie . "'");
// ruleid-next-line: sql-injection-php-hint
mysqli_real_query($db, "SELECT * FROM accounts WHERE name = '" . $_GET["name"] . "'");
