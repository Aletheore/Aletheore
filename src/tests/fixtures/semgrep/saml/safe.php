<?php
$settings = new OneLogin_Saml2_Settings([
    'strict' => true, // ok: php-saml-strict-validation-disabled
]);

$unrelated = ['strict' => false]; // ok: php-saml-strict-validation-disabled
