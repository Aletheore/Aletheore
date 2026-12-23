<?php
function f(\Pay\PayClient $client, $repo) {
  $client->Refund($r);  // effect: call Pay.Refund
  $repo->Refund($r);  // not an effect
}
