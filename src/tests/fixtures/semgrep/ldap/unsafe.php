<?php
$filter = '(uid=' . $_GET['uid'] . ')';
ldap_search($connection, 'ou=people', $filter); // ruleid: php-ldap-injection
