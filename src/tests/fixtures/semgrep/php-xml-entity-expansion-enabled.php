<?php
libxml_disable_entity_loader(false); // ruleid: php-xml-entity-expansion-enabled
libxml_disable_entity_loader(true); // ok: php-xml-entity-expansion-enabled

$xml = '<!DOCTYPE doc [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><doc>&xxe;</doc>';
simplexml_load_string($xml, SimpleXMLElement::class, LIBXML_NOENT); // ruleid: php-xml-entity-expansion-enabled
simplexml_load_file($path, SimpleXMLElement::class, LIBXML_DTDLOAD | LIBXML_NONET); // ruleid: php-xml-entity-expansion-enabled
$document->loadXML($xml, LIBXML_NOENT | LIBXML_NONET); // ruleid: php-xml-entity-expansion-enabled
$document->load($path, LIBXML_DTDLOAD); // ruleid: php-xml-entity-expansion-enabled
$document->loadXML($xml); // ok: php-xml-entity-expansion-enabled
