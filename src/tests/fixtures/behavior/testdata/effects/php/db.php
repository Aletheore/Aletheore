<?php
use App\Models\Order; use Illuminate\Support\Facades\DB;
function f(Album $album) {
  Order::create(['id' => 1]);  // effect: write orders
  DB::table('carts')->where('id', 1)->delete();  // effect: delete carts
  $album->create([]);  // not an effect
}
