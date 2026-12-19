<?php

namespace App\Http\Controllers;

class UserController
{
    public function me()
    {
        return response()->json(['me' => true]);
    }

    public function show(string $id)
    {
        return response()->json(['id' => $id]);
    }

    public function post(string $uid, string $pid)
    {
        return response()->json(['uid' => $uid, 'pid' => $pid]);
    }

    public function deletePost(string $uid, string $pid)
    {
        return response()->json(['uid' => $uid, 'pid' => $pid]);
    }
}
