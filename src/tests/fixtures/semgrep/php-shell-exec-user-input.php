<?php
// ruleid: php-shell-exec-user-input
system("ls " . $_GET['dir']);
// ruleid: php-shell-exec-user-input
exec("grep " . $_POST['pattern'] . " /var/log/app.log");
// ruleid: php-shell-exec-user-input
shell_exec($_REQUEST['cmd']);
// ruleid: php-shell-exec-user-input
passthru("cat " . $_COOKIE['file']);
// ruleid: php-shell-exec-user-input
popen("tail -n 10 " . $_GET['log'], "r");
// ruleid: php-shell-exec-user-input
proc_open("sh -c " . $_POST['script'], $descriptors, $pipes);
// ruleid: php-shell-exec-user-input
`ls {$_GET['dir']}`;

$cmd = $_POST['cmd'];
// ruleid: php-shell-exec-user-input
system($cmd);
$dir = $_GET['dir'];
// ruleid: php-shell-exec-user-input
`ls $dir`;
// ruleid: php-shell-exec-user-input
`$dir`;

// Case-insensitive and global-namespace calls.
// ruleid: php-shell-exec-user-input
\System("ls " . $_GET['dir']);
// ruleid: php-shell-exec-user-input
EXEC($_POST['cmd']);
// ruleid: php-shell-exec-user-input
\shell_exec($_REQUEST['cmd']);

// Partial sanitization leaves trailing tainted input reported.
// ruleid: php-shell-exec-user-input
system("ls " . escapeshellarg($_GET['a']) . " ; " . $_GET['b']);

// Array-form proc_open with a tainted executable is still dangerous.
// ruleid: php-shell-exec-user-input
proc_open([$_GET['bin'], "--version"], $descriptors, $pipes);

// Safe: sanitized with escapeshellarg / escapeshellcmd.
// ok: php-shell-exec-user-input
system(escapeshellarg($_GET['x']));
// ok: php-shell-exec-user-input
system("ls " . escapeshellarg($_GET['dir']));
// ok: php-shell-exec-user-input
exec("ping -c 1 " . \EscapeShellArg($_POST['host']));
$safeArg = escapeshellarg($_REQUEST['arg']);
// ok: php-shell-exec-user-input
`ls $safeArg`;
// ok: php-shell-exec-user-input
passthru(escapeshellcmd("grep foo " . $_COOKIE['file']));

// Safe: literal commands, non-command args, array-form proc_open with literal binary, and other receivers.
// ok: php-shell-exec-user-input
system("ls -la /tmp");
// ok: php-shell-exec-user-input
`whoami`;
// ok: php-shell-exec-user-input
popen("date", $_GET['mode']);
// ok: php-shell-exec-user-input
proc_open(['ls', '-la', $_GET['dir']], $descriptors, $pipes);
// ok: php-shell-exec-user-input
proc_open(array("ls", "-la", $_GET['dir']), $descriptors, $pipes);
// ok: php-shell-exec-user-input
$pdo->exec($_GET['sql']);
// ok: php-shell-exec-user-input
Custom\exec($_GET['cmd']);
