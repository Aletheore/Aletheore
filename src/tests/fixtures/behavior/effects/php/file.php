<?php
use Illuminate\Support\Facades\Storage;
function f($shop) {
  file_put_contents('/data/a.txt', 'x');  // effect: write /data/a.txt
  unlink('/data/a.txt');  // effect: delete /data/a.txt
  Storage::disk('media')->put('a', 'x');  // effect: write media
  $shop->put('a', 'x');  // not an effect
}
