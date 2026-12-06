<?php
// ruleid: php-unserialize-user-input
unserialize($_GET['payload']);
// ruleid: php-unserialize-user-input
unserialize($_POST['payload']);
// ruleid: php-unserialize-user-input
unserialize($_REQUEST['payload']);
// ruleid: php-unserialize-user-input
unserialize($_COOKIE['payload']);
// ruleid: php-unserialize-user-input
unserialize(file_get_contents("php://input"));
$data = $_POST['payload'];
// ruleid: php-unserialize-user-input
unserialize($data);
// ruleid: php-unserialize-user-input
\unserialize($_GET['payload']);
// ruleid: php-unserialize-user-input
unserialize($data, ['allowed_classes' => true]);

// ok: php-unserialize-user-input
unserialize($_GET['payload'], ['allowed_classes' => false]);
// ok: php-unserialize-user-input
\unserialize($_POST['payload'], ['allowed_classes' => false]);
// ok: php-unserialize-user-input
unserialize($data, ['allowed_classes' => false]);
// ok: php-unserialize-user-input
unserialize('a:0:{}');
// ok: php-unserialize-user-input
unserialize(file_get_contents('trusted-cache.txt'));
