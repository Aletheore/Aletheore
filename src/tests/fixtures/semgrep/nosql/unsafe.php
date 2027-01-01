<?php
function findUsers($users) {
    return $users->find($_GET['filter']); // ruleid: php-nosql-injection
}

function findUsersFromLaravelInput($users) {
    $filter = request()->all();
    return $users->find($filter); // ruleid: php-nosql-injection
}

function findUsersFromLaravelJsonBody($users) {
    $filter = json_decode(request()->getContent(), true);
    return $users->find($filter); // ruleid: php-nosql-injection
}

function findUsersFromSymfonyJsonBody($users, $request) {
    $filter = $request->toArray();
    return $users->find($filter); // ruleid: php-nosql-injection
}
