<?php

namespace App\Http\Middleware;

use Closure;
use Illuminate\Http\Request;

/** Ground truth from Laravel's own router: the route it matched and the controller method it ran. */
class Truth
{
    public function handle(Request $request, Closure $next)
    {
        $response = $next($request);
        $route = $request->route();
        if ($route !== null && $route->getControllerClass() !== null) {
            $response->headers->set('X-Truth-Route', '/'.ltrim($route->uri(), '/'));
            $response->headers->set('X-Truth-Handler', $route->getActionMethod());
            $response->headers->set('X-Truth-File', 'app/Http/Controllers/'.class_basename($route->getControllerClass()).'.php');
        }

        return $response;
    }
}
