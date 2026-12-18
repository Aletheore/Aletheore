<?php
$children = $repository->findBy(['id' => $ids]);
foreach ($items as $item) { consume($children); }

