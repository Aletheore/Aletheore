<?php
// ruleid-next-line: csrf-disabled-php
Route::post('/transfer', $handler)->withoutMiddleware(VerifyCsrfToken::class);
// ok: csrf-disabled-php
Route::post('/transfer', $handler)->middleware(VerifyCsrfToken::class);
