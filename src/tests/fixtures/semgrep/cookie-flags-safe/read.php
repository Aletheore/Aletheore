<?php
// setcookie() is only mentioned here, not called. // ok: cookie-flags-missing-hint
if (0 !== stripos($header, 'Set-Cookie:')) { // ok: cookie-flags-missing-hint
    return;
}
assertMatchesRegularExpression('#^Set-Cookie:\\s+#', $response); // ok: cookie-flags-missing-hint
