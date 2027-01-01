<?php
function walk($node, $depth) {
    if ($node === null || $depth >= 10) return;
    walk($node->parent, $depth + 1);
}
