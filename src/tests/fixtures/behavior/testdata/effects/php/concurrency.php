<?php
function f($cat) {
  sleep(5);  // effect: sleep 5
  pcntl_fork();  // effect: spawn
  $cat->sleep(5);  // not an effect
}
