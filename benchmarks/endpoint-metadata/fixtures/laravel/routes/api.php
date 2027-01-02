<?php

use App\Http\Controllers\ItemController;
use Illuminate\Support\Facades\Route;

Route::get('/health', fn () => response('ok', 200));

Route::get('/items', [ItemController::class, 'index']);

Route::middleware('auth:sanctum')->group(function () {
    Route::get('/me', [ItemController::class, 'me']);
    Route::post('/items', [ItemController::class, 'store'])->middleware('throttle:60,1');
    Route::delete('/items/{id}', [ItemController::class, 'destroy']);
});
