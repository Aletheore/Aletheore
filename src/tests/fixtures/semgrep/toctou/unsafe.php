<?php
if (file_exists($path)) { // ruleid: php-toctou-path-hint
    return file_get_contents($path);
}
