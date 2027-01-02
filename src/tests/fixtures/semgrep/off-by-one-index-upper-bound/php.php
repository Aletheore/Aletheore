<?php
function getValue($values, $index) {
  if ($index <= count($values)) { // ruleid: off-by-one-index-upper-bound
    return $values[$index];
  }
}
function getSafe($values, $index) { if ($index < count($values)) return $values[$index]; }
