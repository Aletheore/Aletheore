<?php
function findUsers($users) {
    return $users->find($_GET['filter']); // ruleid: php-nosql-injection
}
