<?php
// ruleid-next-line: open-redirect-php-hint
header("Location: " . $_GET["next"]);
// ok: open-redirect-php-hint
header("Location: /account");
