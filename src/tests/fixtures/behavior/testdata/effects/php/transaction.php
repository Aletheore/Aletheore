<?php
use Illuminate\Support\Facades\DB;
function f($bank) {
  DB::transaction(function () { go(); });  // effect: begin
  $bank->transaction(1);  // not an effect
}
