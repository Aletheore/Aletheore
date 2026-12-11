<?php

namespace App\Http\Controllers;

class ItemController
{
    public function index()
    {
        return response()->json(['items' => []]);
    }

    public function show(string $id)
    {
        return response()->json(['id' => $id]);
    }
}
