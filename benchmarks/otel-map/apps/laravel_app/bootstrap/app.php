<?php

use App\Http\Middleware\Truth;
use Illuminate\Foundation\Application;
use Illuminate\Foundation\Configuration\Exceptions;
use Illuminate\Foundation\Configuration\Middleware;

// A throwaway key for this run, so no secret is committed.
$key = 'base64:'.base64_encode(random_bytes(32));
putenv("APP_KEY=$key");
$_ENV['APP_KEY'] = $_SERVER['APP_KEY'] = $key;

return Application::configure(basePath: dirname(__DIR__))
    ->withRouting(web: __DIR__.'/../routes/web.php')
    ->withMiddleware(function (Middleware $middleware) {
        $middleware->validateCsrfTokens(except: ['*']);
        $middleware->append(Truth::class);
    })
    ->withExceptions(function (Exceptions $exceptions) {
    })
    ->create();
