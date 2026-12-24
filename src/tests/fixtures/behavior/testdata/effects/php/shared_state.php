<?php
function f($n) {
  $_SESSION['total'] = $n;  // effect: write $_SESSION.total
  $local = [];
  $local['total'] = $n;  // not an effect
}
