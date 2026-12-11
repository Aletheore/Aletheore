<?php

namespace App\Http\Controllers;

class RootController
{
    public function index()
    {
        return response()->json(['ok' => true]);
    }

    public function health()
    {
        return response()->json(['ok' => true]);
    }

    public function file(string $name)
    {
        return response()->json(['name' => $name]);
    }

    public function order()
    {
        return response()->json(['created' => true], 201);
    }
}
