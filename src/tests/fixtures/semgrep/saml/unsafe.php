<?php
// ruleid-next-line: php-saml-strict-validation-disabled
$settings = new OneLogin_Saml2_Settings([
    'strict' => false,
    'debug' => false,
]);

// ruleid-next-line: php-saml-strict-validation-disabled
$auth = new OneLogin_Saml2_Auth([
    "strict" => false,
]);
