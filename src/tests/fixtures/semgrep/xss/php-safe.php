<?php
function render_profile(): void {
    $name = htmlspecialchars($_GET['name'], ENT_QUOTES, 'UTF-8');
    echo $name; // ok: php-xss-taint
}
