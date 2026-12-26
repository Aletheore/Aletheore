<?php
function near(float $value): bool {
    $loose = $value == 0.1; // ruleid: floating-point-equality-literal
    if ($value === 0.1) { // ruleid: floating-point-strict-equality-literal
        return true;
    }
    return $value === 1;
}
