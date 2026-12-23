<?php
function f($bag) {
  setcookie('sid', 'x', ['secure' => true]);  // effect: cookie sid
  header('X-A: 1');  // effect: header X-A
  $bag->json([], 404);  // not an effect
  return response()->json([], 404);  // effect: status 404
}
