<?php
ldap_search($connection, 'ou=people', '(objectClass=person)'); // ok: php-ldap-injection
