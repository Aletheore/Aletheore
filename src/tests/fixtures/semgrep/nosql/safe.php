<?php
function findActiveUsers($users) {
    return $users->find(['active' => true]); // ok: php-nosql-injection
}
