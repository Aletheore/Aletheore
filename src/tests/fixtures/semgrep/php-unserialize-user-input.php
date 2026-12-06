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

// ruleid: php-unserialize-user-input
unserialize(file_get_contents('PHP://INPUT'));
// ruleid: php-unserialize-user-input
unserialize(file_get_contents("Php://Input", false));
// ok: php-unserialize-user-input
unserialize(file('php://input'));
// ok: php-unserialize-user-input
\Unserialize(\FiLe('PHP://INPUT'));
// ruleid: php-unserialize-user-input
unserialize(\FiLe('PHP://INPUT')[0]);
$lines = file('php://input');
// ruleid: php-unserialize-user-input
unserialize($lines[0]);
// ruleid: php-unserialize-user-input
unserialize(implode('', $lines));
// ok: php-unserialize-user-input
unserialize(file_get_contents('php://output'));
// ruleid: php-unserialize-user-input
unserialize(file('php://input')[0] . trim($suffix));
// ok: php-unserialize-user-input
unserialize(file('php://input', FILE_IGNORE_NEW_LINES), ['allowed_classes' => true]);
$input = 'php://input';
// ruleid: php-unserialize-user-input
unserialize(file_get_contents($input));
// ruleid: php-unserialize-user-input
unserialize(file_get_contents('php://' . 'input'));
$array_lines = file('php://input');
// ok: php-unserialize-user-input
unserialize($array_lines);
$reassigned = file('php://input');
$reassigned = $_GET['payload'];
// ruleid: php-unserialize-user-input
unserialize($reassigned);
$appended = file('php://input');
$appended .= $_GET['payload'];
// ruleid: php-unserialize-user-input
unserialize($appended);
