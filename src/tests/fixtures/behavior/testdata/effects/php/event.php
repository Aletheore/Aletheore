<?php
use PhpAmqpLib\Channel\AMQPChannel; use Illuminate\Support\Facades\Event;
function f(AMQPChannel $ch, $sock) {
  $ch->basic_publish($msg, 'orders', 'paid');  // effect: publish orders
  Event::dispatch(new OrderPaid(1));  // effect: publish OrderPaid
  SendReport::dispatch(1);  // effect: publish SendReport
  $sock->basic_publish($msg, 'orders');  // not an effect
}
