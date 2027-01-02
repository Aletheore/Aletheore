<?php
// ruleid-next-line: php-unbounded-recursion
function walk($node) {
    if ($node === null) return;
    walk($node->parent);
}
