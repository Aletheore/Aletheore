<?php
use Illuminate\Support\Facades\Log;
function f($tree) {
  Log::error('x', ['email' => $e]);  // effect: log error
  $tree->error('x');  // not an effect
}
