<?php
function render_profile(): void {
    $name = $_GET['name'];
    echo $name; // ruleid: php-xss-taint
}
