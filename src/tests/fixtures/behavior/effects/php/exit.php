<?php
function f($door) {
  $door->exit(2);  // not an effect
  exit(2);  // effect: exit 2
}
