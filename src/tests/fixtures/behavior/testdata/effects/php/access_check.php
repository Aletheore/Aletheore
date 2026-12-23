<?php
use Illuminate\Support\Facades\Gate;
function f($user, $doc) {
  Gate::authorize('update', $doc);  // effect: role update
  if (!$user->is_admin) { abort(403); }  // effect: role is_admin
  if ($doc->is_empty) { return; }  // not an effect
}
