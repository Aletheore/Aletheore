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

// ruleid-next-line: php-saml-strict-validation-disabled
$settings = new \OneLogin\Saml2\Settings([
    'strict' => false,
]);

// The installed php-saml API commonly receives the settings object through Auth.
// ruleid-next-line: php-saml-strict-validation-disabled
new \OneLogin\Saml2\Auth($settings);

// ruleid-next-line: php-saml-strict-validation-disabled
new OneLogin\Saml2\Auth(['strict' => false]);
