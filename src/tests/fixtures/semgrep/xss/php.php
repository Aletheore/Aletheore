<?php
function render_profile(): void {
    $name = $_GET['name'];
    echo $name; // ruleid: php-xss-taint
    echo $_COOKIE['name']; // ruleid: php-xss-taint
    $payload = json_decode(file_get_contents("php://input"));
    echo $payload->name; // ruleid: php-xss-taint
}
