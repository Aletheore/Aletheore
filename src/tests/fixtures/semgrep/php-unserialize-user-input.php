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

// ruleid: php-unserialize-user-input
Unserialize($_GET['payload']);
// ruleid: php-unserialize-user-input
UNserialize($_POST['payload']);
// ruleid: php-unserialize-user-input
\Unserialize($_REQUEST['payload']);
// ruleid: php-unserialize-user-input
unserialize(file_get_contents('php://input', false, $ctx));
// ruleid: php-unserialize-user-input
unserialize(file_get_contents("php://input", true));
// ok: php-unserialize-user-input
Unserialize($_GET['payload'], ['allowed_classes' => false]);
// ok: php-unserialize-user-input
\Unserialize($_POST['payload'], ['allowed_classes' => false]);
// ok: php-unserialize-user-input
unserialize(file_get_contents('trusted-cache.txt', true));
// ok: php-unserialize-user-input
$obj->unserialize($_POST['payload']);
// ok: php-unserialize-user-input
Custom\unserialize($_POST['payload']);
// ruleid: php-unserialize-user-input
unserialize(\File_Get_Contents('php://input', false));
// ruleid: php-unserialize-user-input
unserialize(file('php://input')[0]);
// ok: php-unserialize-user-input
unserialize(file('trusted-cache.txt')[0]);
// ok: php-unserialize-user-input
unserialize($obj->file_get_contents('php://input'));
// ok: php-unserialize-user-input
unserialize(Custom\file_get_contents('php://input'));
