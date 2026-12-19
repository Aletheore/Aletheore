<?php
// ruleid: php-include-user-input
include $_GET['page'];
// ruleid: php-include-user-input
require_once 'pages/' . $_POST['page'] . '.php';
// ruleid: php-include-user-input
include_once($_REQUEST['page']);
// ruleid: php-include-user-input
require __DIR__ . '/' . $_COOKIE['page'];
// ruleid: php-include-user-input
include $_SERVER['REQUEST_URI'];
// ruleid: php-include-user-input
require_once 'pages/' . $_SERVER['HTTP_X_PAGE'];

// ok: php-include-user-input
include $_SERVER['DOCUMENT_ROOT'] . '/header.php';
// ok: php-include-user-input
include __DIR__ . '/header.php';
// ok: php-include-user-input
require 'config.php';
