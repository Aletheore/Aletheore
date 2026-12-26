<?php
use Illuminate\Support\Facades\Http;
function f($q) {
  Http::timeout(5)->post('https://x.io/pay', []);  // effect: POST /pay
  $q->post('x', []);  // not an effect
}
