<?php

namespace App\Http\Controllers;

use App\Http\Requests\StoreItemRequest;
use App\Models\Item;

class ItemController extends Controller
{
    public function index(): array
    {
        return [];
    }

    public function me(): Item
    {
        return new Item();
    }

    public function store(StoreItemRequest $request): Item
    {
        return response()->json(new Item(), 201);
    }

    public function destroy(int $id)
    {
        return response()->noContent();
    }
}
