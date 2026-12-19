<?php

use App\Http\Controllers\ItemController;
use App\Http\Controllers\RootController;
use App\Http\Controllers\UserController;
use Illuminate\Support\Facades\Route;

Route::get('/', [RootController::class, 'index']);
Route::get('/health', [RootController::class, 'health']);
Route::get('/users/me', [UserController::class, 'me']);
Route::get('/users/{id}', [UserController::class, 'show'])->whereNumber('id');
Route::get('/users/{uid}/posts/{pid}', [UserController::class, 'post']);
Route::delete('/users/{uid}/posts/{pid}', [UserController::class, 'deletePost']);
Route::get('/files/{name}', [RootController::class, 'file'])->where('name', '.*');
Route::post('/orders', [RootController::class, 'order']);

Route::prefix('api/v1')->group(function () {
    Route::get('/items', [ItemController::class, 'index']);
    Route::get('/items/{id}', [ItemController::class, 'show'])->whereNumber('id');
});
