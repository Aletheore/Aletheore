<?php
foreach ($items as $item) {
    // ruleid-next-line: php-database-query-in-loop
    $repository->find($item->id);
}
