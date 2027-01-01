<?php
if ("1.10" < "1.9") { } // ruleid: lexical-version-string-comparison
if (version_compare("1.10", "1.9") > 0) { }
