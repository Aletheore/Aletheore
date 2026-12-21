<?php

function vulnerable_mysqli_concat($conn) {
    // ruleid: php-sql-user-input
    mysqli_query($conn, "SELECT * FROM users WHERE name = '" . $_GET['name'] . "'");
}

function vulnerable_mysqli_variable($conn) {
    $id = $_POST['id'];
    // ruleid: php-sql-user-input
    mysqli_query($conn, "DELETE FROM users WHERE id = $id");
}

function vulnerable_mysql_legacy($conn) {
    $name = $_REQUEST['name'];
    // ruleid: php-sql-user-input
    mysql_query("SELECT * FROM users WHERE name = '" . $name . "'", $conn);
}

function vulnerable_pdo_query($pdo) {
    $email = $_GET['email'];
    // ruleid: php-sql-user-input
    $pdo->query("SELECT * FROM users WHERE email = '$email'");
}

function vulnerable_pdo_exec($pdo) {
    $role = $_COOKIE['role'];
    // ruleid: php-sql-user-input
    $pdo->exec("UPDATE users SET role = '" . $role . "'");
}

function safe_mysqli_prepared($conn) {
    $name = $_GET['name'];
    $stmt = $conn->prepare("SELECT * FROM users WHERE name = ?");
    $stmt->bind_param("s", $name);
    // ok: php-sql-user-input
    $stmt->execute();
}

function safe_pdo_prepared($pdo) {
    $email = $_POST['email'];
    $stmt = $pdo->prepare("SELECT * FROM users WHERE email = ?");
    // ok: php-sql-user-input
    $stmt->execute([$email]);
}

function safe_constant_queries($conn, $pdo) {
    // ok: php-sql-user-input
    mysqli_query($conn, "SELECT id, name FROM users");
    // ok: php-sql-user-input
    $pdo->query("SELECT COUNT(*) FROM users");
}

function safe_intval_and_cast($conn, $pdo) {
    $id = intval($_GET['id']);
    // ok: php-sql-user-input
    mysqli_query($conn, "SELECT * FROM users WHERE id = $id");
    $limit = (int) $_GET['limit'];
    // ok: php-sql-user-input
    $pdo->query("SELECT * FROM users LIMIT $limit");
}

function safe_escaped($conn, $pdo) {
    $name = mysqli_real_escape_string($conn, $_POST['name']);
    // ok: php-sql-user-input
    mysqli_query($conn, "SELECT * FROM users WHERE name = '$name'");
    $email = $pdo->quote($_GET['email']);
    // ok: php-sql-user-input
    $pdo->query("SELECT * FROM users WHERE email = $email");
}
