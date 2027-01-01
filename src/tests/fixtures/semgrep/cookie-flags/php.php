<?php
// ruleid-next-line: cookie-flags-missing-hint
setcookie("session", $token);
// ok: cookie-flags-missing-hint
setcookie("session", $token, ["secure" => true, "httponly" => true, "samesite" => "Lax"]);
