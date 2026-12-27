<?php
function f(Request $request) {
  $request->validate([
    'amount' => 'required|min:1',  // effect: range amount
  ]);
  $plain = [
    'amount' => 'min',  // not an effect
  ];
}
