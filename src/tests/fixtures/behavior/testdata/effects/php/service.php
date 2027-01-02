<?php
use Illuminate\Support\Facades\Mail;
function f($radio) {
  Mail::to('a')->send(new Welcome());  // effect: send email
  $radio->send(1);  // not an effect
}
