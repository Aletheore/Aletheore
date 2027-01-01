<?php

function unsafeDecodedObject($db) {
    $payload = json_decode(file_get_contents("php://input"));
    $query = "SELECT * FROM accounts WHERE name = '" . $payload->name . "'";
    // ruleid-next-line: sql-injection-php-hint
    $db->query($query);
}

function unsafeDecodedArray($db) {
    $payload = json_decode(file_get_contents("php://input"), true);
    $query = "SELECT * FROM accounts WHERE name = '" . $payload['name'] . "'";
    // ruleid-next-line: sql-injection-php-hint
    $db->query($query);
}

function safeBoundDecodedArray($db) {
    $payload = json_decode(file_get_contents("php://input"), true);
    // ok: sql-injection-php-hint
    $db->prepare("SELECT * FROM accounts WHERE name = ?");
}
