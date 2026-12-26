<?php
if (file_exists($marker)) { // ok: php-toctou-path-hint
    return file_get_contents($path);
}
return file_get_contents($path); // ok: php-toctou-path-hint
