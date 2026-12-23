<?php
use Illuminate\Support\Facades\Cache;
function f($m) {
  Cache::put('user:1', 'x', 60);  // effect: write user:1
  Cache::forget('user:1');  // effect: delete user:1
  $m->put('user:2', 'x');  // not an effect
}
