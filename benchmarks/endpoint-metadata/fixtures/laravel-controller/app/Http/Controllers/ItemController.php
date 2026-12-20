<?php

namespace App\Http\Controllers;

class ItemController extends Controller
{
    public function __construct()
    {
        $this->middleware('auth', ['except' => ['index']]);
    }

    public function index() { return []; }
    public function store() { return response()->json([], 201); }
    public function destroy($id) { return response()->noContent(); }
}
