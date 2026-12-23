<?php
function f($job) {
  shell_exec('git status');  // effect: run git
  $job->exec('git status');  // not an effect
}
