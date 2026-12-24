<?php
function f() {
  try { g(); } catch (IOException $e) { }  // effect: swallowed IOException
  throw new RuntimeException('x');  // effect: raised RuntimeException
}
function h() { return new RuntimeException('x'); }  // not an effect
