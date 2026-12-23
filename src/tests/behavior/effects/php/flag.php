<?php
use Laravel\Pennant\Feature;
function f($bag) {
  if (Feature::active('new-checkout')) { go(); }  // effect: check new-checkout
  $bag->active('x');  // not an effect
}
