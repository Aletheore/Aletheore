<?php
function f($x, $bag) {
  md5($x);  // effect: hash md5
  unserialize($x);  // effect: deserialize php
  password_hash($x, PASSWORD_BCRYPT);  // effect: hash PASSWORD_BCRYPT
  $bag->md5($x);  // not an effect
}
